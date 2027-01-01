#!/usr/bin/env python3
"""Banc de l'assistant (versions 0.2.1 à 0.2.3, puis 1.1.0 ; le calque Battleground en 1.4.0) : joue chaque scenario et imprime le tableau.

Usage : python3 -B portes_assistant.py            (PWSH = chemin de pwsh, par defaut `pwsh`)

Chaque scenario vit dans un dossier temporaire neuf (le « monde ») :
  <monde>/<paquet>/    un faux paquet : copie de la branche (readyroom_agent.lua, envoi/, assistant/, le .cmd). Dans la copie de
                       assistant/noyau.ps1, la zone PLATEFORME (planificateur, processus, profils, psscripts.ini)
                       est remplacee par banc/assistant/doublures.ps1 ; rien d'autre n'est change. Le chemin porte une espace et
                       une apostrophe : les guillemets comptent.
  <monde>/profil/      un faux profil Windows : Saved Games\\DCS..., dcs.log, hooks, .rrlog et marqueurs
  <monde>/E/           (porte « saved games ») un « Saved Games » deplace hors du profil, que la doublure du registre designe
  <monde>/ancien/      l'ancien dossier d'une tache en place (scenario « autre dossier »)
  <monde>/ctrl/        l'etat des doublures (monde.json), le journal de leurs appels : hors de l'audit
PowerShell est lance avec un environnement vide (pas de proxy, pas de secret) et un HOME hors du monde.
Le faux serveur de l'envoi (banc/envoi/faux_serveur.py) tient la route ; il garde ce qu'il recoit.
Code de sortie : 1 s'il reste au moins un ecart.
"""
import fcntl
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

ici = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(ici), "envoi"))
from faux_serveur import FauxServeur  # noqa: E402
sys.path.insert(0, ici)
import masques_temps  # noqa: E402     # addendum 4 : le seul fragment dependant de l'instant dans la comparaison des diagnostics
sys.path.insert(0, os.path.join(os.path.dirname(ici), "envoi"))
import fixtures_battleground as fxb  # noqa: E402      # 1.4.0 : les lignes de Battleground (la lecture que le faux psql rend), aux noms neutres
import reference_bg as refbg  # noqa: E402
import pg_banc  # noqa: E402   # (le mot de passe repérable du banc)

RACINE = os.environ.get("AGENT_RACINE") or os.path.dirname(os.path.dirname(ici))     # AGENT_RACINE=<copie> : jouer une autre copie (mutations)
PWSH = os.environ.get("PWSH") or "pwsh"
ENVOI_BANC = os.path.join(RACINE, "banc", "envoi")
HARNAIS = os.path.join(ici, "essai_assistant.ps1")
ANALYSE = os.path.join(ENVOI_BANC, "analyse_ast.ps1")
ESSAI_CONFIG = os.path.join(ENVOI_BANC, "essai_config.ps1")
FICHIERS_ASSISTANT = ["assistant.ps1", "noyau.ps1", "textes.ps1"]
COMPTE = "SERVEUR\\dcs"
JETON = "JETON-DU-BANC-123"
ROUTE = "/api/agent/rrlog"
MAINTENANT = int(time.time())
H = 3600
J = 86400

lignes = []             # (porte, attendu, mesure, verdict)
VIOLATIONS = []         # ce que l'assistant a touche hors de ses droits (porte « ce qu'il touche »)
REQUETES_MAUVAISES = []
NB_RUNS = [0]
TEXTE_VU = []           # tout ce que le banc a lu comme sortie, hors configuration : la porte « diagnostic » y cherche le jeton
JETONS_A_CHERCHER = set()
TMPS = []


def ajoute(porte, attendu, mesure, ok):
    lignes.append((porte, attendu, str(mesure), "OK" if ok else "ECART"))


def lire(chemin, mode="rb"):
    with open(chemin, mode) as f:
        return f.read()


def sha256_fichier(chemin):
    return hashlib.sha256(lire(chemin)).hexdigest()


# addendum 1 (A5) : la version du paquet vient de maj.json, jamais d'un litteral ; seuls la revision de la tache (1) et celle du chargeur ("1") sont ecrites en dur
_MJ_REPO = json.loads(lire(os.path.join(RACINE, "maj.json"), "r"))
VER_PAQUET = _MJ_REPO["noyau"]                                                    # ex. 1.3.1
VER_SUIV = ".".join(VER_PAQUET.split(".")[:2] + [str(int(VER_PAQUET.split(".")[2]) + 1)])      # le patch suivant : la « nouvelle » version simulee
_VUES = re.findall(r"(?m)^## RRA-V(\d+\.\d+\.\d+)", lire(os.path.join(RACINE, "CHANGELOG.md"), "r"))
VER_PREC = _VUES[_VUES.index(VER_PAQUET) + 1]      # la version publiee avant (section suivante du CHANGELOG), pour les ecarts de version


def rel(p, base):
    return os.path.relpath(p, base).replace(os.sep, "/")


def instantane(racine, sauf=("ctrl", "home")):
    d = {}
    for dp, dn, fn in os.walk(racine):
        if dp == racine:
            dn[:] = [x for x in dn if x not in sauf]
        for n in dn:
            d[rel(os.path.join(dp, n), racine)] = ("d",)
        for n in fn:
            p = os.path.join(dp, n)
            st = os.stat(p)
            try:
                empreinte = hashlib.sha1(lire(p)).hexdigest()
            except OSError:          # un fichier que le banc a rendu illisible a dessein (serverSettings.lua, 1.4.2) : sa taille et sa date suffisent
                empreinte = "illisible"
            d[rel(p, racine)] = ("f", st.st_size, st.st_mtime_ns, empreinte)
    return d


def differences(avant, apres):
    res = {}
    for k in sorted(set(avant) | set(apres)):
        a, b = avant.get(k), apres.get(k)
        if a != b:
            res[k] = "cree" if a is None else ("supprime" if b is None else "modifie")
    return res


def port_libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def serveur(jeton=JETON, **kw):
    s = FauxServeur(jeton=jeton)
    s.regler(**kw)
    s.demarrer()
    return s


def contenu_rrlog(fini=True):
    L = ["H\trrlog\t4\t0.2.0\tMission test\tCaucasus\t1985-06-15\t28800\t2026-11-26T01:00:00Z",
         "J\t5.000\t2026-11-26T01:00:05Z\tconnexion\t2\tPilote\tucid-0001\t2\t"]
    if fini:
        L.append("F\t2026-11-26T02:00:00Z\t3600.000\tfin\tH=1,C=9,J=1,O=0,P=0,E=0,D=0,S=60,Z=0,M=0,A=0")
    return ("\n".join(L) + "\n").encode("utf-8")


def pose_age(chemin, secondes):
    t = MAINTENANT - secondes
    os.utime(chemin, (t, t))


class Monde:
    """Un monde de banc : un faux paquet, un faux profil, l'etat des doublures."""

    def __init__(self, nom_paquet="paquet d'essai", sous_paquet=None, instances=("DCS.server",), langue="fr", compte=COMPTE, src=None):
        self.src = src or RACINE        # l'arbre dont le faux paquet est la copie (par defaut celui qu'on eprouve)
        self.racine = tempfile.mkdtemp(prefix="rrassist_")
        TMPS.append(self.racine)
        self.compte, self.langue = compte, langue
        self.ctrl = os.path.join(self.racine, "ctrl")
        self.home = os.path.join(self.racine, "home")
        self.profil = os.path.join(self.racine, "profil")
        self.ancien = os.path.join(self.racine, "ancien")
        self.sg = os.path.join(self.profil, "Saved Games")      # le dossier Saved Games CHOISI (peut etre deplace hors du profil)
        self.env_extra = {}
        base = os.path.join(self.racine, sous_paquet) if sous_paquet else self.racine
        self.paquet = os.path.join(base, nom_paquet)
        for d in (self.ctrl, self.home, os.path.join(self.home, "tmp"), os.path.join(self.profil, "Saved Games"), self.paquet):
            os.makedirs(d, exist_ok=True)
        self.cwd = os.path.join(self.racine, "cwd")
        os.makedirs(self.cwd)
        self._copie_paquet(self.paquet)
        self.inst = {}
        for n in instances:
            self.ajoute_instance(n)
        self.monde = {
            "identite": compte, "profil": self.profil, "saved_games_brut": None, "processus": [], "tache": None, "psscripts": None,
            "machine": {"Machine": "SERVEUR", "Windows": "Windows Server 2019 Standard 10.0.17763 (build 17763)", "PowerShell": "5.1.17763.1", "Politiques": []},
            "passe_lignes": [], "journal_passe": os.path.join(self.paquet, "envoi", "readyroom_envoi.log"),
        }
        self.ecrire_monde()

    # ---- le faux paquet
    def _copie_paquet(self, dest):
        os.makedirs(os.path.join(dest, "envoi"), exist_ok=True)
        os.makedirs(os.path.join(dest, "assistant"), exist_ok=True)
        for f in ("readyroom_agent.lua", "readyroom_agent_noyau.lua", "readyroom_agent_reglages.lua", "maj.json"):
            if os.path.exists(os.path.join(self.src, f)):       # la base 1.0.0 (diagnostic jumeau) n'a que le hook monolithique
                shutil.copy(os.path.join(self.src, f), dest)
        for f in os.listdir(os.path.join(self.src, "envoi")):
            shutil.copy(os.path.join(self.src, "envoi", f), os.path.join(dest, "envoi"))
        shutil.copy(os.path.join(self.src, "ReadyRoom_Assistant.cmd"), dest)
        for f in FICHIERS_ASSISTANT:
            shutil.copy(os.path.join(self.src, "assistant", f), os.path.join(dest, "assistant"))
        noyau = os.path.join(dest, "assistant", "noyau.ps1")
        t = lire(noyau).decode("utf-8")
        i, j = t.index("#region PLATEFORME\n"), t.index("#endregion PLATEFORME\n")
        doubles = lire(os.path.join(ici, "doublures.ps1")).decode("utf-8")
        t = t[:i] + doubles + "\n" + t[j:]
        with open(noyau, "wb") as f:
            f.write(t.encode("utf-8"))      # le BOM de tete est conserve par le decodage utf-8 (U+FEFF en tete du texte)

    def ancien_dossier(self, avec_config=None, jeton="JETON-B", **cfg):
        """L'ancien dossier d'une tache en place : un envoi/ avec son script et, si on le donne, sa configuration."""
        env = os.path.join(self.ancien, "envoi")
        os.makedirs(env, exist_ok=True)
        for f in ("readyroom_envoi.ps1", "installer_envoi.ps1"):
            shutil.copy(os.path.join(RACINE, "envoi", f), env)
        if avec_config:
            c = {"adresse": avec_config, "jeton": jeton, "dossier": os.path.join(self.inst_chemin(), "Logs", "ReadyRoom")}
            c.update(cfg)
            with open(os.path.join(env, "readyroom_envoi.json"), "w", encoding="utf-8") as f:
                json.dump(c, f)
        return env

    def inst_chemin(self, nom="DCS.server"):
        return os.path.join(self.sg, nom)

    def ajoute_instance(self, nom, age_log=None, avec_logs=True, avec_config=False):
        p = self.inst_chemin(nom)
        os.makedirs(p, exist_ok=True)
        if avec_config:
            os.makedirs(os.path.join(p, "Config"), exist_ok=True)
        if avec_logs:
            os.makedirs(os.path.join(p, "Logs"), exist_ok=True)
            log = os.path.join(p, "Logs", "dcs.log")
            with open(log, "w", encoding="utf-8") as f:
                f.write("2026-11-26 01:00:00.000 INFO    DCS: demarrage\n")
            pose_age(log, age_log if age_log is not None else 3600)
        self.inst[nom] = p
        return p

    # ---- l'etat des doublures
    def ecrire_monde(self):
        with open(os.path.join(self.ctrl, "monde.json"), "w", encoding="utf-8") as f:
            json.dump(self.monde, f)

    def tache(self, **kw):
        """Pose la « tache » : par defaut celle du paquet, ce compte, S4U, prete, dernier resultat 0."""
        script = os.path.join(self.paquet, "envoi", "readyroom_envoi.ps1")
        t = {"Lisible": True, "Existe": True, "Etat": "Ready", "Compte": self.compte, "Connexion": "S4U", "Execute": "powershell.exe",
             "Arguments": '-NoProfile -ExecutionPolicy Bypass -File "' + script + '"', "DernierResultat": 0,
             "DernierLancement": MAINTENANT - 300, "ProchainLancement": MAINTENANT + 300}
        if "script" in kw:
            t["Arguments"] = '-NoProfile -ExecutionPolicy Bypass -File "' + kw.pop("script") + '"'
        t.update(kw)
        self.monde["tache"] = t
        self.ecrire_monde()

    def processus(self, *liste):
        self.monde["processus"] = [{"Nom": n, "Compte": self.compte, "Debut": MAINTENANT - age} for n, age in liste]
        self.ecrire_monde()

    def appels(self):
        p = os.path.join(self.ctrl, "appels.jsonl")
        if not os.path.exists(p):
            return []
        return [json.loads(l) for l in lire(p, "r").splitlines() if l.strip()]

    # ---- les fichiers du monde
    def hook_en_place(self, nom="DCS.server", version=None, mode=None):
        """L'agent en place dans une instance. Sans version (ou 1.3.1) : celui du paquet, au format 1.3.x (le chargeur dans Scripts\\Hooks,
        le noyau et les reglages dans Scripts\\ReadyRoom). Avec une autre version : l'agent MONOLITHIQUE 1.0.0 (banc/assistant/hook_1.0.0.lua),
        sa ligne de version changee. mode : le reglage MODE (dans les reglages, ou dans le fichier monolithique). Rend le chemin du hook."""
        inst = self.inst_chemin(nom)
        d = os.path.join(inst, "Scripts", "Hooks")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "readyroom_agent.lua")
        regle_mode = lambda t_: re.sub(r'(?m)^(\s*MODE\s*=\s*)"[a-z]+"', lambda m: m.group(1) + '"%s"' % mode, t_, count=1) if mode else t_
        if version and version != VER_PAQUET:
            t = lire(os.path.join(ici, "hook_1.0.0.lua")).decode("latin-1")
            t = t.replace('local RR_VERSION = "1.0.0"', 'local RR_VERSION = "%s"' % version)
            with open(p, "wb") as f:
                f.write(regle_mode(t).encode("latin-1"))
            pose_age(p, 3600)
            return p
        shutil.copy(os.path.join(self.paquet, "readyroom_agent.lua"), p)
        pose_age(p, 3600)
        if not os.path.exists(os.path.join(self.paquet, "readyroom_agent_noyau.lua")):
            return p                                           # paquet 1.0.0 : le hook est monolithique
        da = os.path.join(inst, "Scripts", "ReadyRoom")
        os.makedirs(da, exist_ok=True)
        shutil.copy(os.path.join(self.paquet, "readyroom_agent_noyau.lua"), os.path.join(da, "readyroom_agent_noyau.lua"))
        t = lire(os.path.join(self.paquet, "readyroom_agent_reglages.lua")).decode("latin-1")
        with open(os.path.join(da, "readyroom_agent_reglages.lua"), "wb") as f:
            f.write(regle_mode(t).encode("latin-1"))
        pose_age(os.path.join(da, "readyroom_agent_noyau.lua"), 3600)
        pose_age(os.path.join(da, "readyroom_agent_reglages.lua"), 3600)
        return p

    def config_paquet(self, **kw):
        c = {"adresse": "http://127.0.0.1:9" + ROUTE, "jeton": JETON, "dossier": os.path.join(self.inst_chemin(), "Logs", "ReadyRoom")}
        c.update(kw)
        c = {k: v for k, v in c.items() if v is not None}
        p = os.path.join(self.paquet, "envoi", "readyroom_envoi.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(c, f)
        return p

    def rrlog(self, nom, marqueur=None, age_s=300, fini=True, instance="DCS.server"):
        d = os.path.join(self.inst_chemin(instance), "Logs", "ReadyRoom")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, nom)
        with open(p, "wb") as f:
            f.write(contenu_rrlog(fini))
        pose_age(p, age_s)
        if marqueur:
            with open(p + "." + marqueur, "w") as f:
                f.write("2026-11-26T01:30:00Z 201\n")
            pose_age(p + "." + marqueur, age_s)
        return p

    def journal(self, lignes_, chemin=None):
        p = chemin or os.path.join(self.paquet, "envoi", "readyroom_envoi.log")
        with open(p, "w", encoding="utf-8") as f:
            f.write("".join(l + "\n" for l in lignes_))
        return p

    # ---- l'execution
    def env(self):
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.home, "TMPDIR": os.path.join(self.home, "tmp"),
                "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "LANG": "C.UTF-8",
                "RR_BANC_MONDE": os.path.join(self.ctrl, "monde.json"), "RR_BANC_APPELS": os.path.join(self.ctrl, "appels.jsonl"), **self.env_extra}

    def autorises(self):
        """Ce que l'assistant peut creer ou modifier (§3.11) : la configuration et les diagnostics du paquet, le hook et ses
        dossiers, le dossier Logs\\ReadyRoom ; et le journal de l'envoi, que seule la doublure de la tache ecrit."""
        p = re.escape(rel(self.paquet, self.racine))
        if getattr(self, "maj_libre", False):
            # « Mettre a jour » / « Revenir » remplacent le paquet et l'agent des instances, par conception (§2 du cadrage 1.3.0)
            return [p + r"/.*", re.escape(rel(self.sg, self.racine)) + r"/.*"]
        i = re.escape(rel(self.sg, self.racine))      # sous le dossier Saved Games choisi, ou qu'il soit : jamais sous le seul profil
        return [p + r"/envoi/readyroom_envoi\.json", p + r"/diagnostic_\d{8}-\d{6}\.txt", p + r"/envoi/readyroom_envoi\.log",
                i + r"/[^/]+/Scripts", i + r"/[^/]+/Scripts/Hooks", i + r"/[^/]+/Scripts/Hooks/readyroom_agent\.lua",
                i + r"/[^/]+/Scripts/ReadyRoom", i + r"/[^/]+/Scripts/ReadyRoom/readyroom_agent_noyau\.lua", i + r"/[^/]+/Scripts/ReadyRoom/readyroom_agent_reglages\.lua",
                p + r"/corbeille", p + r"/corbeille/readyroom_agent_reglages\.[^/]+\.lua",
                p + r"/maj(/.*)?", p + r"/maj\.json", p + r"/envoi/readyroom_maj\.ps1", p + r"/envoi/readyroom_envoi\.json",   # 1.3.0 : le suivi de la mise a jour et ses reglages
                i + r"/[^/]+/Logs/ReadyRoom"] + (
                # addendum 1 (A7) : le choix de langue (la seule chose que la fenetre ecrit de son propre chef) n'est permis qu'a l'operation « fenetre » ; aucune autre n'a le droit d'y toucher
                [p + r"/ReadyRoom_Assistant\.json"] if any(isinstance(o_, dict) and o_.get("op") == "fenetre" for o_ in getattr(self, "ops_courantes", ())) else [])

    def jouer(self, ops, supprimables=(), exiger_inchange=False, timeout=300):
        """Joue une suite d'operations dans UN processus PowerShell ; rend (sorties, differences, sortie brute).
        supprimables : motifs des seules suppressions permises (cases du §3.8)."""
        sc = {"paquet": self.paquet, "compte": self.compte, "langue": self.langue, "ops": ops}
        self.ops_courantes = ops      # addendum 1 (A7) : ce que cette passe a le droit d'ecrire depend de ses operations
        scp, sop = os.path.join(self.ctrl, "scenario.json"), os.path.join(self.ctrl, "sortie.json")
        with open(scp, "w", encoding="utf-8") as f:
            json.dump(sc, f)
        if os.path.exists(sop):
            os.remove(sop)
        avant = instantane(self.racine)
        p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", HARNAIS, scp, sop], cwd=self.cwd, env=self.env(),
                           capture_output=True, timeout=timeout)
        apres = instantane(self.racine)
        NB_RUNS[0] += 1
        brut = (p.stdout + p.stderr).decode("utf-8", "replace")
        diff = differences(avant, apres)
        ok_re = [re.compile("^" + x + "$") for x in self.autorises()]
        if getattr(self, "maj_libre", False):      # la reprise d'une pose interrompue et les echanges de precedente\ retirent des fichiers de maj\
            supprimables = list(supprimables) + [re.escape(rel(self.paquet, self.racine)) + r"/maj(/.*)?"]
        sup_re = [re.compile("^" + x + "$") for x in supprimables]
        for k, etat in diff.items():
            if etat == "supprime":
                if not any(r.match(k) for r in sup_re):
                    VIOLATIONS.append(f"[{NB_RUNS[0]}] {k} supprime")
            elif not any(r.match(k) for r in ok_re):
                VIOLATIONS.append(f"[{NB_RUNS[0]}] {k} {etat}")
        if exiger_inchange and diff:
            pass
        sortie = json.load(open(sop, encoding="utf-8-sig")) if os.path.exists(sop) else {"ok": False, "erreur": "pas de sortie : " + brut[:300], "sorties": []}
        TEXTE_VU.append(brut)
        TEXTE_VU.append(json.dumps(sortie, ensure_ascii=False))
        for f in os.listdir(self.paquet):
            if f.startswith("diagnostic_"):
                TEXTE_VU.append(lire(os.path.join(self.paquet, f), "r"))
        return sortie, diff, brut

    def op(self, ops, **kw):
        s, diff, brut = self.jouer(ops, **kw)
        return s, diff

    def verifie_requetes(self, srv, attendu):
        """Aucune requete autre que la sonde : un POST, sans X-RR-Fichier ni X-RR-Sha256, au corps vide."""
        for rec in srv.recus:
            h = rec["entetes"]
            if rec["methode"] != "POST" or "X-RR-Fichier" in h or "X-RR-Sha256" in h or rec["brut"]:
                REQUETES_MAUVAISES.append(f"{rec['methode']} {rec['chemin']}")
        return len(srv.recus) == attendu


def etat(sortie, i_op, cle):
    for e in sortie["sorties"][i_op]["r"]:
        if e["Cle"] == cle:
            return e
    raise KeyError(cle)


def pwsh_json(argv, env=None, timeout=120):
    p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive"] + argv, capture_output=True, timeout=timeout,
                       env=env or {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tempfile.gettempdir(), "DOTNET_NOLOGO": "1",
                                   "POWERSHELL_TELEMETRY_OPTOUT": "1"})
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")


def ast(chemin):
    rc, out = pwsh_json(["-File", ANALYSE, chemin])
    return json.loads(out)


# ================================================================== analyse statique : syntaxe, 5.1, encodage, textes
CHEMINS = {f: os.path.join(RACINE, "assistant", f) for f in FICHIERS_ASSISTANT}
CMD = os.path.join(RACINE, "ReadyRoom_Assistant.cmd")
OCTETS = {f: lire(p) for f, p in CHEMINS.items()}
ASTS = {f: ast(p) for f, p in CHEMINS.items()}

ajoute("syntaxe", "le parseur de PowerShell lit les trois .ps1 d'assistant/ sans erreur",
       " ; ".join(f"{f} : {len(ASTS[f]['erreurs'])} erreur(s)" for f in FICHIERS_ASSISTANT),
       all(not ASTS[f]["erreurs"] for f in FICHIERS_ASSISTANT))

PS7_TYPES = {"TernaryExpressionAst", "PipelineChainAst", "NullConditionalMemberAccessAst", "NullConditionalIndexExpressionAst"}
PS7_JETONS = {"QuestionQuestion", "QuestionQuestionEquals", "QuestionDot", "QuestionLBracket", "AndAnd", "OrOr", "Question"}
PS7_PARAMS = {"Parallel", "SkipCertificateCheck", "SkipHttpErrorCheck", "AsHashtable", "AsByteStream", "Depth", "ThrottleLimit",
              "NoProxy", "SslProtocol", "Authentication", "Token", "ResponseHeadersVariable"}
PS7_TEXTE = [r"ToHexString", r"HashData", r"\[(System\.)?IO\.Path\]::Join\(", r"GetRelativePath", r"\$IsWindows", r"\$IsLinux",
             r"\$IsMacOS", r"\$IsCoreCLR", r"\$PSStyle", r"Get-Error", r"Join-String", r"Test-Json", r"utf8NoBOM", r"::Move\([^)]*,[^)]*,",
             r"Get-Date\s+-AsUTC", r"-AsUTC", r"-Parallel", r"-SkipCertificateCheck", r"-SkipHttpErrorCheck", r"\[ordered\]\s*@\{\s*\}\s*\|\s*ConvertTo-Json -AsArray"]
mauvais = []
for f in FICHIERS_ASSISTANT:
    a, txt = ASTS[f], OCTETS[f].decode("utf-8-sig")
    for k in sorted(PS7_TYPES & set(a["types"])):
        mauvais.append(f"{f} : {k}")
    for k in sorted(PS7_JETONS & set(a["jetons"])):
        mauvais.append(f"{f} : jeton {k}")
    for k in sorted(PS7_PARAMS & set(a["params"])):
        mauvais.append(f"{f} : -{k}")
    if a["clean"]:
        mauvais.append(f"{f} : bloc clean")
    for rx in PS7_TEXTE:
        if re.search(rx, txt):
            mauvais.append(f"{f} : {rx}")
ajoute("5.1", "l'arbre syntaxique des trois .ps1 n'a aucune construction propre à PowerShell 7 (ni ?? ?. ternaire && || -Parallel -SkipCertificateCheck -SkipHttpErrorCheck…) ni paramètre interdit, ni API .NET absente de 5.1",
       "aucune" if not mauvais else "; ".join(mauvais), not mauvais)

# encodage : les trois .ps1 en UTF-8 avec BOM ; le .cmd en ASCII, CRLF ; .gitattributes
enc = []
for f in FICHIERS_ASSISTANT:
    b = OCTETS[f]
    if not b.startswith(b"\xef\xbb\xbf"):
        enc.append(f"{f} : pas de BOM")
    try:
        b.decode("utf-8")
    except UnicodeDecodeError:
        enc.append(f"{f} : UTF-8 invalide")
cmd_b = lire(CMD)
if any(x >= 128 for x in cmd_b):
    enc.append("cmd : octet hors ASCII")
if cmd_b.count(b"\n") != cmd_b.count(b"\r\n") or b"\r" not in cmd_b:
    enc.append("cmd : fins de ligne non CRLF")
utiles = [l for l in cmd_b.decode("ascii", "replace").splitlines() if l.strip() and not l.lower().startswith("@echo")]
cmd_cmd = [l for l in utiles if "powershell.exe" in l.lower()]
if len(cmd_cmd) != 1 or cmd_cmd[0] != 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0assistant\\assistant.ps1" %*' or not any(l.strip() == "if errorlevel 1 pause" for l in utiles):
    enc.append(f"cmd : commande {cmd_cmd}")
ga = lire(os.path.join(RACINE, ".gitattributes"), "r").splitlines()
if "*.cmd eol=crlf" not in [l.strip() for l in ga]:
    enc.append(".gitattributes : ligne *.cmd eol=crlf absente")
ajoute("encodage", "les trois .ps1 en UTF-8 avec BOM ; le .cmd en ASCII, CRLF, une seule commande utile et une pause si PowerShell rend un code non nul ; .gitattributes porte *.cmd eol=crlf",
       "conforme" if not enc else "; ".join(enc), not enc)

# textes : mêmes clés, aucune valeur vide, libellés au mot près, toutes les clés utilisées existent
LIBELLES = {
    "titre": ("Ready Room — assistant de l'agent", "Ready Room — agent assistant"), "instance": ("Instance DCS", "DCS instance"),
    "agent": ("Agent (hook)", "Agent (hook)"), "envoi": ("Envoi", "Upload"), "tache": ("Tâche planifiée", "Scheduled task"),
    "rr": ("Ready Room", "Ready Room"), "envois": ("Derniers envois", "Recent uploads"), "extinction": ("Envoi à l'extinction", "Upload at shutdown"),
    "installer": ("Installer ou mettre à jour", "Install or update"), "tester": ("Tester la liaison", "Test the connection"),
    "passe": ("Lancer une passe", "Run a pass now"), "diagnostic": ("Enregistrer le diagnostic", "Save diagnostics"),
    "desinstaller": ("Désinstaller", "Uninstall"), "actualiser": ("Actualiser", "Refresh"), "resultat": ("Résultat", "Result"),
    "adresse": ("Adresse de la Ready Room", "Ready Room address"),
    "adresse_aide": ("La racine suffit : l'assistant ajoute /api/agent/rrlog.", "The root is enough: the assistant adds /api/agent/rrlog."),
    "jeton": ("Jeton", "Token"),
    "jeton_aide": ("Remis par l'escadre. Vide = garder l'actuel.", "Given by the air wing. Empty = keep the current one."),
    "compte": ("Compte de la tâche", "Task account"), "paquet": ("Dossier du paquet", "Package folder"),
    "case_agent": ("l'agent (hook)", "the agent (hook)"), "case_envoi": ("l'envoi et sa tâche", "the upload and its task"),
}
rc, out = pwsh_json(["-Command", ". '" + CHEMINS["textes.ps1"] + "'; ConvertTo-Json -InputObject (Get-TablesTextes) -Depth 4"])
tables = json.loads(out)
fr_, en_ = tables["fr"], tables["en"]
manque_cles = sorted(set(fr_) ^ set(en_))
vides = sorted(k for t_ in (fr_, en_) for k, v in t_.items() if not str(v).strip())
ecart_lib = [k for k, (f, e) in LIBELLES.items() if fr_.get(k) != f or en_.get(k) != e]
sources = "".join(OCTETS[f].decode("utf-8-sig") for f in ("assistant.ps1", "noyau.ps1"))
utilisees = set(re.findall(r"""(?:Get-Texte \$\w+|\bT) '([a-z_0-9]+)'""", sources)) | set(re.findall(r"return '((?:refus|motif)_[a-z_]+)'", sources))
prefixes = {"cert_": ["nom", "chaine", "date", "indisponible", "poignee"], "couleur_": ["vert", "orange", "rouge", "gris"]}
for pfx, suf in prefixes.items():
    utilisees |= {pfx + s for s in suf}
utilisees |= set(re.findall(r"@\('(ui_desinst_[a-z]+)'", sources))
absentes = sorted(k for k in utilisees if k not in fr_)
# les marques {0}, {1}... sont les mêmes dans les deux langues
marques_diff = [k for k in fr_ if k in en_ and sorted(re.findall(r"\{\d\}", fr_[k])) != sorted(re.findall(r"\{\d\}", en_[k]))]
ECRIT = ("Diagnostic écrit dans : {0} — joignez ce fichier à votre message.", "Diagnostics written to: {0} — attach this file to your message.")
cles_diag_ok = all(k not in t_ for t_ in (fr_, en_) for k in ("ui_diag_copie", "ui_diag_pas_copie")) and (fr_.get("ui_diag_ecrit"), en_.get("ui_diag_ecrit")) == ECRIT
SG = {"diag_saved_games": ("Dossier Saved Games : {0} (source : {1})", "Saved Games folder: {0} (source: {1})"),
      "ui_aucune_instance": ("Aucune instance DCS trouvée pour le compte {0} dans {1}", "No DCS instance found for account {0} in {1}"),
      "diag_instances_aucune": ("Aucune instance DCS trouvée pour le compte {0} dans {1}", "No DCS instance found for account {0} in {1}")}
ecart_sg = [k for k, (f, e) in SG.items() if fr_.get(k) != f or en_.get(k) != e]
marques_sg = {k: (sorted(re.findall(r"\{\d\}", fr_.get(k, ""))), sorted(re.findall(r"\{\d\}", en_.get(k, "")))) for k in SG}
marques_sg_ok = all(a == b and a == ["{0}", "{1}"] for a, b in marques_sg.values())
ok_t = not manque_cles and not vides and not ecart_lib and not absentes and not marques_diff and len(fr_) > 100 and cles_diag_ok and not ecart_sg and marques_sg_ok
ajoute("textes", "fr et en ont exactement les mêmes clés, aucune valeur vide ; les libellés du §3.10 au mot près (23) ; les trois clés des Saved Games au mot près ; toute clé utilisée par le code existe ; mêmes marques {n} des deux côtés",
       f"{len(fr_)} clés fr, {len(en_)} clés en ; clés non partagées : {manque_cles or 'aucune'} ; valeurs vides : {vides or 'aucune'} ; libellés différents : {ecart_lib or 'aucun'} ; "
       f"clés utilisées absentes : {absentes or 'aucune'} ; marques différentes : {marques_diff or 'aucune'} ; ui_diag_copie et ui_diag_pas_copie retirées, ui_diag_ecrit au mot près : {cles_diag_ok} ; "
       f"trois clés du §3.4 au mot près : {not ecart_sg} (écarts {ecart_sg or 'aucun'}), marques {{0}} {{1}} des deux côtés : {marques_sg_ok}", ok_t)

# ================================================================== instances
m = Monde(instances=())
m.ajoute_instance("DCS", age_log=2 * J, avec_config=True)
m.ajoute_instance("DCS.openbeta_server", age_log=1 * J)
m.ajoute_instance("DCS.server", age_log=1 * H)
m.ajoute_instance("DCS.vide", avec_logs=False)
m.ajoute_instance("Autre", age_log=60, avec_config=True)
s, _ = m.op([{"op": "instances"}, {"op": "situation"}])
noms = [i["Nom"] for i in s["sorties"][0]["r"]]
prop = s["sorties"][1]["r"]["Proposee"]["Nom"] if s["ok"] and s["sorties"][1]["r"]["Proposee"] else None
ajoute("instances", "un profil à DCS, DCS.openbeta_server, DCS.server (le dcs.log le plus récent), un dossier DCS.vide sans Config ni Logs, un dossier Autre : trois instances, DCS.server proposée",
       f"instances {noms} ; proposée {prop}" + ("" if s["ok"] else " ; ERREUR " + s.get("erreur", "")),
       s["ok"] and sorted(noms) == ["DCS", "DCS.openbeta_server", "DCS.server"] and prop == "DCS.server" and noms[0] == "DCS.server")

# ================================================================== saved games (version 0.2.3)
def sg_monde(valeur=None, instances=("DCS.openbeta",), deplace=False, env_extra=None):
    mm = Monde(instances=())
    if deplace:
        mm.sg = os.path.join(mm.racine, "E", "Saved Games")
        os.makedirs(mm.sg)
    mm.monde["saved_games_brut"] = valeur
    mm.env_extra = env_extra or {}
    for n in instances:
        mm.ajoute_instance(n)
    mm.ecrire_monde()
    return mm


def sg_mesure(mm, ops_plus=()):
    s_, _ = mm.op([{"op": "dossier"}, {"op": "instances"}] + list(ops_plus))
    if not s_["ok"]:
        return s_, None, [], "ERREUR " + s_.get("erreur", "")
    d_ = s_["sorties"][0]["r"]
    return s_, d_, [i["Nom"] for i in s_["sorties"][1]["r"]], ""


def sous(chemin, base):
    return os.path.normpath(chemin) == os.path.normpath(base)


# (a) valeur absente
ma = sg_monde(None)
sa, da, na, ea = sg_mesure(ma)
ok_a = da is not None and da["Source"] == "profil" and sous(da["Chemin"], os.path.join(ma.profil, "Saved Games")) and na == ["DCS.openbeta"]
# (b) %USERPROFILE%\Saved Games
mb = sg_monde("%USERPROFILE%\\Saved Games")
sb, db, nb_, eb = sg_mesure(mb)
ok_b = db is not None and db["Source"] == "registre" and sous(db["Chemin"], os.path.join(mb.profil, "Saved Games")) and nb_ == ["DCS.openbeta"]
# (c) valeur absolue hors du profil ; <profil>\Saved Games sans instance
mc = sg_monde(None, deplace=True)
mc.monde["saved_games_brut"] = mc.sg
mc.ecrire_monde()
os.makedirs(os.path.join(mc.inst_chemin("DCS.openbeta"), "Logs"), exist_ok=True)
sc_, dc, nc, ec = sg_mesure(mc, [{"op": "diagnostic"}])
diag_c = sc_["sorties"][2]["r"]["texte"] if sc_["ok"] else ""
ligne_c = [l for l in diag_c.splitlines() if l.startswith("Dossier Saved Games : ")]
ok_c = (dc is not None and dc["Source"] == "registre" and sous(dc["Chemin"], mc.sg) and nc == ["DCS.openbeta"]
        and len(ligne_c) == 1 and ligne_c[0] == f"Dossier Saved Games : {dc['Chemin']} (source : registre)"
        and not os.listdir(os.path.join(mc.profil, "Saved Games")))
# (d) valeur vers un dossier qui n'existe pas
md = sg_monde(None)
md.monde["saved_games_brut"] = os.path.join(md.racine, "Z", "n_existe_pas")
md.ecrire_monde()
sd, dd, nd, ed = sg_mesure(md)
ok_d = dd is not None and dd["Source"] == "profil" and sous(dd["Chemin"], os.path.join(md.profil, "Saved Games")) and nd == ["DCS.openbeta"]
# (e) %userprofile%\Jeux (minuscules), variable d'environnement USERPROFILE du processus qui pointe ailleurs
me_ = sg_monde("%userprofile%\\Jeux", instances=())
me_.sg = os.path.join(me_.profil, "Jeux")
os.makedirs(me_.sg)
me_.ajoute_instance("DCS.openbeta")
ailleurs = os.path.join(me_.racine, "ailleurs")
os.makedirs(os.path.join(ailleurs, "Jeux", "DCS.leurre", "Logs"))
me_.env_extra = {"USERPROFILE": ailleurs}
me_.ecrire_monde()
se, de, ne, ee = sg_mesure(me_)
ok_e = de is not None and de["Source"] == "registre" and sous(de["Chemin"], os.path.join(me_.profil, "Jeux")) and ne == ["DCS.openbeta"]
# (f) le cas (c), puis « Installer »
srv = serveur()
mf = sg_monde(None, deplace=True)
mf.monde["saved_games_brut"] = mf.sg
mf.ecrire_monde()
os.makedirs(os.path.join(mf.inst_chemin("DCS.openbeta"), "Logs"), exist_ok=True)
sf, df, nf, ef = sg_mesure(mf)
sf2, diff_f = mf.op([{"op": "installer", "instance": "DCS.openbeta", "adresse": srv.adresse, "jeton": JETON, "agent": True, "envoi": True}])
rf = sf2["sorties"][0]["r"] if sf2["ok"] else {"Ok": False}
hook_f = os.path.join(mf.sg, "DCS.openbeta", "Scripts", "Hooks", "readyroom_agent.lua")
hook_ok_f = os.path.exists(hook_f) and lire(hook_f) == lire(os.path.join(mf.paquet, "readyroom_agent.lua"))
sous_profil = [k for k in diff_f if k.startswith(rel(mf.profil, mf.racine) + "/")]
cfg_f = json.load(open(os.path.join(mf.paquet, "envoi", "readyroom_envoi.json"), encoding="utf-8")) if os.path.exists(os.path.join(mf.paquet, "envoi", "readyroom_envoi.json")) else {}
dossier_f = sous(cfg_f.get("dossier", ""), os.path.join(mf.sg, "DCS.openbeta", "Logs", "ReadyRoom"))
srv.arreter()
ok_f = (sf["ok"] and sf2["ok"] and rf["Ok"] and nf == ["DCS.openbeta"] and hook_ok_f and not sous_profil and not os.listdir(os.path.join(mf.profil, "Saved Games")) and dossier_f)
etiq = lambda ok_, d_, n_: f"{d_['Source'] if d_ else None}, {n_}" if d_ is not None else "ERREUR"
ajoute("saved games",
       "(a) valeur absente : profil, une instance ; (b) %USERPROFILE%\\Saved Games : registre, la même ; (c) valeur absolue hors du profil : registre, DCS.openbeta trouvée sous E, ligne diag_saved_games au diagnostic ; "
       "(d) dossier inexistant : profil ; (e) %userprofile%\\Jeux avec USERPROFILE du processus ailleurs : registre, sous le profil du compte ; (f) le cas (c) puis Installer : hook sous E, rien sous le profil",
       f"(a) {etiq(ok_a, da, na)} ; (b) {etiq(ok_b, db, nb_)} ; (c) {etiq(ok_c, dc, nc)}, ligne diagnostic : {ligne_c[0] if ligne_c else None} ; (d) {etiq(ok_d, dd, nd)} ; "
       f"(e) {etiq(ok_e, de, ne)}, dossier sous le profil : {bool(de) and sous(de['Chemin'], os.path.join(me_.profil, 'Jeux'))} ; "
       f"(f) installation Ok {rf['Ok']}, hook sous E : {hook_ok_f}, créations sous le profil : {sous_profil or 'aucune'}, dossier des enregistrements de la configuration sous E : {dossier_f}",
       ok_a and ok_b and ok_c and ok_d and ok_e and ok_f)

# ================================================================== agent
m = Monde()
m.processus()
resultats = []
# 1 absent
s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
resultats.append(("absent", etat(s, 0, "agent")))
# 2 version 0.1.3
m.hook_en_place(version="0.1.3")
s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
resultats.append(("0.1.3", etat(s, 0, "agent")))
# 3 version du paquet, eteint
m.hook_en_place(mode="eteint")
s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
resultats.append(("eteint", etat(s, 0, "agent")))
# 4 version du paquet, complet, DCS demarre apres la pose (le hook a ete pose il y a 1 h)
m.hook_en_place()
m.processus(("DCS_server", 1800))
s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
resultats.append(("complet, DCS apres", etat(s, 0, "agent")))
# 5 DCS demarre avant la pose
m.processus(("DCS_server", 2 * H))
s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
resultats.append(("complet, DCS avant", etat(s, 0, "agent")))
attendu_c = ["rouge", "orange", "orange", "vert", "orange"]
couleurs = [e["Couleur"] for _, e in resultats]
redem = "edémarrez DCS" in (resultats[4][1]["Titre"] + resultats[4][1]["Detail"])
ajoute("agent", "hook absent ; version 0.1.3 ; version du paquet en eteint ; version du paquet en complet, DCS démarré après la pose ; même chose, DCS démarré avant",
       " ; ".join(f"{n} : {e['Couleur']} ({e['Titre']})" for n, e in resultats) + f" ; « redémarrez DCS » : {redem}",
       couleurs == attendu_c and redem)

# ================================================================== adresse
m = Monde()
formes = [("https://rr.example.org", "https://rr.example.org/api/agent/rrlog"), ("https://rr.example.org/", "https://rr.example.org/api/agent/rrlog"),
          ("https://rr.example.org/readyroom", "https://rr.example.org/readyroom/api/agent/rrlog"),
          ("https://rr.example.org/api/agent/rrlog", "https://rr.example.org/api/agent/rrlog"),
          ("rr.example.org", "https://rr.example.org/api/agent/rrlog"), ("  https://rr.example.org  ", "https://rr.example.org/api/agent/rrlog"),
          ("http://127.0.0.1:8080", "http://127.0.0.1:8080/api/agent/rrlog")]
refus = ["http://rr.example.org", ""]
s, _ = m.op([{"op": "adresse", "saisie": x} for x, _ in formes] + [{"op": "adresse", "saisie": x} for x in refus])
det = []
ok = s["ok"]
if ok:
    for i, (x, att) in enumerate(formes):
        r = s["sorties"][i]["r"]
        det.append(f"{x!r} → {r['Adresse'] if r['Ok'] else 'refus'}")
        ok = ok and r["Ok"] and r["Adresse"] == att
    for j, x in enumerate(refus):
        r = s["sorties"][len(formes) + j]["r"]
        det.append(f"{x!r} → {'refus : ' + r['Motif'] if not r['Ok'] else r['Adresse']}")
        ok = ok and (not r["Ok"]) and bool(r["Motif"].strip())
ajoute("adresse", "les six formes du §3.5 (racine, racine et barre, chemin, route déjà là, sans schéma, avec espaces) et l'adresse du banc ; http://rr.example.org et une chaîne vide",
       " ; ".join(det) + ("" if s["ok"] else " ; ERREUR " + s.get("erreur", "")), ok)


# ================================================================== installer
def config_acceptee(chemins):
    """Joue la fonction commune (extraite de assistant/noyau.ps1 par l'arbre syntaxique) sur des configurations."""
    td = tempfile.mkdtemp(prefix="rrcfg_")
    TMPS.append(td)
    json.dump(chemins, open(os.path.join(td, "liste.json"), "w"))
    rc, out = pwsh_json(["-File", ESSAI_CONFIG, CHEMINS["noyau.ps1"], os.path.join(td, "liste.json"), os.path.join(td, "sortie.json")])
    return json.load(open(os.path.join(td, "sortie.json"), encoding="utf-8-sig")) if os.path.exists(os.path.join(td, "sortie.json")) else []


srv = serveur()
m = Monde(nom_paquet="paquet d'essai")
inst = m.inst_chemin()
os.makedirs(os.path.join(inst, "Logs"), exist_ok=True)
assert not os.path.exists(os.path.join(inst, "Scripts")) and not os.path.exists(os.path.join(inst, "Logs", "ReadyRoom"))
s, diff = m.op([{"op": "installer", "instance": "DCS.server", "adresse": srv.adresse, "jeton": JETON, "agent": True, "envoi": True}])
r = s["sorties"][0]["r"] if s["ok"] else {"Ok": False, "Lignes": [s.get("erreur", "")], "Sonde": None}
hook = os.path.join(inst, "Scripts", "Hooks", "readyroom_agent.lua")
cfgp = os.path.join(m.paquet, "envoi", "readyroom_envoi.json")
hook_ok = all(os.path.exists(a) and lire(a) == lire(os.path.join(m.paquet, b)) for a, b in (
    (hook, "readyroom_agent.lua"), (os.path.join(inst, "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua"), "readyroom_agent_noyau.lua"),
    (os.path.join(inst, "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua"), "readyroom_agent_reglages.lua")))
dossiers_ok = os.path.isdir(os.path.join(inst, "Scripts", "Hooks")) and os.path.isdir(os.path.join(inst, "Logs", "ReadyRoom"))
brut = lire(cfgp) if os.path.exists(cfgp) else b""
sans_bom = bool(brut) and not brut.startswith(b"\xef\xbb\xbf")
cfg = json.loads(brut.decode("utf-8")) if brut else {}
cfg_juste = (cfg.get("adresse") == srv.adresse and cfg.get("jeton") == JETON and cfg.get("dossier") == os.path.join(inst, "Logs", "ReadyRoom")
             and cfg.get("purge_jours") == 30 and cfg.get("stable_min") == 15 and cfg.get("borne_extinction_s") == 90)
acc = config_acceptee([cfgp]) if brut else []
accepte = bool(acc) and acc[0]["ok"] and acc[0]["purge"] == 30 and acc[0]["stable"] == 15 and acc[0]["borne"] == 90
reg = [a for a in m.appels() if a["f"] == "Register-ScheduledTask"]
script_paquet = os.path.join(m.paquet, "envoi", "readyroom_envoi.ps1")
reg_ok = len(reg) == 1 and reg[0]["a"]["UserId"] == COMPTE and reg[0]["a"]["LogonType"] == "S4U" and script_paquet in reg[0]["a"]["Argument"]
sonde = r.get("Sonde") or {}
sonde_ok = sonde.get("Verdict") == "jeton_accepte" and m.verifie_requetes(srv, 1) and not srv.vus
ok = s["ok"] and r["Ok"] and hook_ok and dossiers_ok and sans_bom and cfg_juste and accepte and reg_ok and sonde_ok
ajoute("installer", "instance sans Scripts\\Hooks ni Logs\\ReadyRoom, aucune configuration, jeton donné : chargeur, noyau et réglages copiés à l'octet ; deux dossiers créés ; JSON UTF-8 sans BOM, accepté par la fonction commune, dossier juste, 30/15/90 ; installer_envoi.ps1 appelé une fois avec -Compte = le compte de session ; tâche enregistrée par lui (doublures)",
       f"Ok {r['Ok']} ; agent à l'octet (chargeur, noyau, réglages) : {hook_ok} ; dossiers : {dossiers_ok} ; JSON sans BOM : {sans_bom}, dossier juste et 30/15/90 : {cfg_juste}, accepté : {accepte} ; "
       f"Register-ScheduledTask : {len(reg)} appel(s), compte {reg[0]['a']['UserId'] if reg else None}, S4U {reg[0]['a']['LogonType'] if reg else None}, script du paquet : {reg_ok} ; "
       f"sonde : {sonde.get('Verdict')}, {len(srv.recus)} requête(s), rien gardé : {not srv.vus}" + ("" if s["ok"] else " ; ERREUR " + s.get("erreur", "")), ok)
srv.arreter()

# ---- installer : garder
srv = serveur(jeton="JETON-A")
JETONS_A_CHERCHER.add("JETON-A")
m = Monde()
inst = m.inst_chemin()
m.config_paquet(adresse=srv.adresse, jeton="JETON-A", purge_jours=10)
hook_av = m.hook_en_place(mode="evenements")
s, diff = m.op([{"op": "installer", "instance": "DCS.server", "adresse": srv.adresse, "jeton": "", "agent": True, "envoi": True}])
r = s["sorties"][0]["r"] if s["ok"] else {"Ok": False, "Lignes": []}
cfg = json.load(open(os.path.join(m.paquet, "envoi", "readyroom_envoi.json"), encoding="utf-8"))
regl_p = os.path.join(inst, "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua")
pkt = lire(os.path.join(m.paquet, "readyroom_agent_reglages.lua")).split(b"\n")
inst_h = lire(regl_p).split(b"\n")
dif = [i for i in range(min(len(pkt), len(inst_h))) if pkt[i] != inst_h[i]]
hook_mode = (len(pkt) == len(inst_h) and len(dif) == 1 and b"MODE" in inst_h[dif[0]] and b'"evenements"' in inst_h[dif[0]]
             and lire(hook_av) == lire(os.path.join(m.paquet, "readyroom_agent.lua"))
             and lire(os.path.join(inst, "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")) == lire(os.path.join(m.paquet, "readyroom_agent_noyau.lua")))
ok = s["ok"] and r["Ok"] and cfg["jeton"] == "JETON-A" and cfg["purge_jours"] == 10 and cfg["stable_min"] == 15 and cfg["borne_extinction_s"] == 90 and hook_mode
ajoute("installer : garder", "configuration en place (jeton A, purge_jours 10) ; jeton vide ; agent en place, réglages en MODE = \"evenements\" : jeton A et purge_jours 10 gardés ; les réglages en place ne sont pas touchés (ils ne diffèrent de ceux du paquet que par la ligne MODE, \"evenements\") ; chargeur et noyau comme ceux du paquet",
       f"Ok {r['Ok']} ; jeton gardé : {cfg.get('jeton') == 'JETON-A'} ; purge_jours {cfg.get('purge_jours')} ; réglages : {len(dif)} ligne(s) différente(s), MODE evenements gardé et agent du paquet : {hook_mode}" + ("" if s["ok"] else " ; ERREUR " + s.get("erreur", "")), ok)
srv.arreter()

# ---- installer : refus (trois cas, rien d'écrit nulle part)
msgs, details, ok = [], [], True
for cas in ("jeton", "http", "programfiles"):
    srv = serveur()
    if cas == "programfiles":
        m = Monde(nom_paquet="ReadyRoom", sous_paquet="Program Files")
    else:
        m = Monde()
    if cas == "http":
        adr, jt = "http://rr.example.org", JETON
    else:
        adr, jt = srv.adresse, ("" if cas == "jeton" else JETON)
    avant = instantane(m.racine)
    s, diff = m.op([{"op": "installer", "instance": "DCS.server", "adresse": adr, "jeton": jt, "agent": True, "envoi": True}])
    r = s["sorties"][0]["r"] if s["ok"] else {"Refus": False, "Lignes": []}
    plan = [a for a in m.appels() if a["f"].endswith("ScheduledTask")]
    rien = not diff and instantane(m.racine) == avant
    msg = " ".join(r["Lignes"])
    msgs.append(msg)
    ok = ok and s["ok"] and r["Refus"] and rien and not plan and bool(msg.strip()) and not srv.recus
    details.append(f"{cas} : refus {r['Refus']}, fichiers changés {len(diff)}, appels au planificateur {len(plan)}, message {msg[:70]!r}")
    srv.arreter()
ok = ok and len(set(msgs)) == 3
ajoute("installer : refus", "jeton vide sans configuration ; adresse http:// distante ; dossier du paquet sous Program Files : rien d'écrit nulle part, aucun appel au planificateur, un message par cas",
       " ; ".join(details) + f" ; trois messages distincts : {len(set(msgs)) == 3}", ok)

# ---- installer : autre dossier
srv = serveur(jeton="JETON-B")
JETONS_A_CHERCHER.add("JETON-B")
m = Monde()
inst = m.inst_chemin()
m.ancien_dossier(avec_config=srv.adresse, jeton="JETON-B", purge_jours=7)
ancien_script = os.path.join(m.ancien, "envoi", "readyroom_envoi.ps1")
m.tache(script=ancien_script)
avant_ancien = {k: v for k, v in instantane(m.racine).items() if k.startswith("ancien")}
s, diff = m.op([{"op": "installer", "instance": "DCS.server", "adresse": srv.adresse, "jeton": "", "agent": False, "envoi": True}])
r = s["sorties"][0]["r"] if s["ok"] else {"Ok": False, "Lignes": []}
apres_ancien = {k: v for k, v in instantane(m.racine).items() if k.startswith("ancien")}
cfg = json.load(open(os.path.join(m.paquet, "envoi", "readyroom_envoi.json"), encoding="utf-8")) if os.path.exists(os.path.join(m.paquet, "envoi", "readyroom_envoi.json")) else {}
reg = [a for a in m.appels() if a["f"] == "Register-ScheduledTask"]
script_paquet = os.path.join(m.paquet, "envoi", "readyroom_envoi.ps1")
dit_ancien = any(m.ancien in l or "ancien" in l for l in r["Lignes"])
ok = (s["ok"] and r["Ok"] and cfg.get("jeton") == "JETON-B" and cfg.get("purge_jours") == 7 and len(reg) == 1 and script_paquet in reg[0]["a"]["Argument"]
      and avant_ancien == apres_ancien and dit_ancien)
ajoute("installer : autre dossier", "tâche en place qui lance le script d'un autre dossier, dont la configuration porte le jeton B ; jeton vide : jeton B repris ; la nouvelle tâche lance le script du paquet ; l'ancien dossier intact",
       f"Ok {r['Ok']} ; jeton B repris : {cfg.get('jeton') == 'JETON-B'}, purge_jours {cfg.get('purge_jours')} ; nouvelle tâche sur le script du paquet : {bool(reg) and script_paquet in reg[0]['a']['Argument']} ; ancien dossier intact : {avant_ancien == apres_ancien} ; le résultat le dit : {dit_ancien}"
       + ("" if s["ok"] else " ; ERREUR " + s.get("erreur", "")), ok)
srv.arreter()

# ================================================================== version 1.1.0 : « dans toutes les instances »
def monde_trois(langue="fr"):
    """DCS.a (Config, agent 1.0.0 en MODE evenements), DCS.b (Scripts\\Hooks, agent 1.0.0), DCS.c (seulement Logs : pas une instance configurée)."""
    mm = Monde(instances=("DCS.a",), langue=langue)
    mm.ajoute_instance("DCS.a", avec_config=True)
    mm.ajoute_instance("DCS.b")
    mm.ajoute_instance("DCS.c")
    mm.hook_en_place("DCS.a", version="1.0.0", mode="evenements")
    mm.hook_en_place("DCS.b", version="1.0.0")
    return mm


def hook_de(mm, nom):
    return os.path.join(mm.inst_chemin(nom), "Scripts", "Hooks", "readyroom_agent.lua")


srv = serveur()
m = monde_trois()
m.processus()
paquet_hook = lire(os.path.join(m.paquet, "readyroom_agent.lua"))
# case décochée : l'instance choisie seule
b_avant_0 = lire(hook_de(m, "DCS.b"))
s0, _ = m.op([{"op": "installer", "instance": "DCS.a", "adresse": srv.adresse, "jeton": JETON, "agent": True, "envoi": False, "toutes": False}])
b_apres_0 = lire(hook_de(m, "DCS.b"))
seule_ok = s0["ok"] and s0["sorties"][0]["r"]["Ok"] and b_apres_0 == b_avant_0 and lire(hook_de(m, "DCS.a")) != b_avant_0
# case cochée : agent et envoi
s1, diff1 = m.op([{"op": "installer", "instance": "DCS.a", "adresse": srv.adresse, "jeton": JETON, "agent": True, "envoi": True, "toutes": True}])
r1 = s1["sorties"][0]["r"] if s1["ok"] else {"Ok": False, "Lignes": [s1.get("erreur", "")]}
ha, hb = lire(hook_de(m, "DCS.a")), lire(hook_de(m, "DCS.b"))
pkt = lire(os.path.join(m.paquet, "readyroom_agent_reglages.lua")).split(b"\n")
reg_a = lire(os.path.join(m.inst_chemin("DCS.a"), "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua")).split(b"\n")
reg_b = lire(os.path.join(m.inst_chemin("DCS.b"), "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua")).split(b"\n")
dif_a = [i for i in range(len(pkt)) if pkt[i] != reg_a[i]] if len(reg_a) == len(pkt) else [-1]
mode_garde = len(dif_a) == 1 and b'"evenements"' in reg_a[dif_a[0]] and reg_b == pkt          # MODE repris de l'agent 1.0.0 dans DCS.a, valeurs par défaut dans DCS.b
noyaux_ok = all(lire(os.path.join(m.inst_chemin(n), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")) == lire(os.path.join(m.paquet, "readyroom_agent_noyau.lua")) for n in ("DCS.a", "DCS.b"))
pas_c = not os.path.exists(os.path.join(m.inst_chemin("DCS.c"), "Scripts"))
lignes1 = "\n".join(r1["Lignes"])
noyau_de = lambda n: os.path.join(m.inst_chemin(n), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")
# DCS.a avait déjà le chargeur (posé par la case décochée) : il n'est pas réécrit, son noyau l'est ; DCS.b reçoit les deux
rapporte = (noyau_de("DCS.a") in lignes1 and noyau_de("DCS.b") in lignes1 and hook_de(m, "DCS.b") in lignes1 and hook_de(m, "DCS.a") not in lignes1
            and "déjà en place" in lignes1 and m.inst_chemin("DCS.c") not in lignes1)
reg1 = [a for a in m.appels() if a["f"] == "Register-ScheduledTask"]
cfgp = os.path.join(m.paquet, "envoi", "readyroom_envoi.json")
cfg1 = json.load(open(cfgp, encoding="utf-8")) if os.path.exists(cfgp) else {}
acc = config_acceptee([cfgp]) if os.path.exists(cfgp) else []
ok = (seule_ok and s1["ok"] and r1["Ok"] and hb == paquet_hook and ha == paquet_hook and noyaux_ok and mode_garde and pas_c and rapporte and len(reg1) == 1
      and cfg1.get("saved_games") == m.sg and cfg1.get("dossier") == os.path.join(m.inst_chemin("DCS.a"), "Logs", "ReadyRoom")
      and bool(acc) and acc[0]["ok"] and acc[0]["sg"] == m.sg)
ajoute("toutes les instances : pose et mise à jour", "trois instances (DCS.a Config + agent 1.0.0 en MODE evenements ; DCS.b Scripts\\Hooks + agent 1.0.0 ; DCS.c seulement Logs) : case décochée, DCS.b garde son agent ; case cochée : le chargeur, le noyau et les réglages du paquet sont posés dans DCS.a (MODE evenements repris de l'agent 1.0.0 dans les réglages) et DCS.b (réglages par défaut), pas dans DCS.c ; chacune est dite au RÉSULTAT ; une seule tâche, une seule configuration, avec saved_games = le dossier Saved Games, acceptée par la fonction commune",
       f"décochée : DCS.b inchangé {seule_ok} ; cochée : Ok {r1['Ok']}, chargeur de DCS.a et DCS.b à l'octet du paquet {ha == paquet_hook and hb == paquet_hook}, noyaux {noyaux_ok}, MODE repris dans les réglages de DCS.a {mode_garde}, DCS.c sans Scripts {pas_c}, chemins au RÉSULTAT {rapporte} ; Register-ScheduledTask {len(reg1)} ; saved_games {cfg1.get('saved_games') == m.sg} ; acceptée {bool(acc) and acc[0]['ok']}" + ("" if s1["ok"] else " ; ERREUR " + s1.get("erreur", "")), ok)
srv.arreter()

# DCS en marche, mission en cours : la pose réussit et le résultat le dit (A3)
det, ok = [], True
for lg, attendu in (("fr", "sera chargé au prochain démarrage de DCS"), ("en", "will be loaded at the next start of DCS")):
    mm = monde_trois(langue=lg)
    mm.processus(("DCS_server", 2 * H))
    s2, _ = mm.op([{"op": "installer", "instance": "DCS.a", "adresse": "", "jeton": "", "agent": True, "envoi": False, "toutes": True}])
    r2 = s2["sorties"][0]["r"] if s2["ok"] else {"Ok": False, "Lignes": [s2.get("erreur", "")]}
    texte2 = "\n".join(r2["Lignes"])
    ok_ = (s2["ok"] and r2["Ok"] and attendu in texte2 and "1.0.0" in texte2 and VER_PAQUET in texte2 and texte2.count(attendu) == 2
           and lire(hook_de(mm, "DCS.b")) == paquet_hook)
    ok = ok and ok_
    det.append(f"{lg} : Ok {r2['Ok']}, la ligne « {attendu} » {texte2.count(attendu)} fois (une par instance), versions dites {'1.0.0' in texte2 and VER_PAQUET in texte2}" + ("" if ok_ else " ; RÉSULTAT : " + texte2[:600].replace("\n", " / ")))
ajoute("toutes les instances : DCS en marche", "DCS_server tourne (démarré il y a 2 h), agent 1.0.0 en place dans DCS.a et DCS.b : la pose réussit (rien ne la refuse ni ne la bloque), le RÉSULTAT dit, pour chaque instance et dans la langue de la fenêtre, que l'agent 1.1.0 sera chargé au prochain démarrage de DCS et que la mission en cours garde l'agent 1.0.0",
       " ; ".join(det), ok)

# ================================================================== addendum 2 : le chargeur
def installer_agent(mm, instance="DCS.server", toutes=False):
    s_, _ = mm.op([{"op": "installer", "instance": instance, "adresse": "", "jeton": "", "agent": True, "envoi": False, "toutes": toutes}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": False, "Lignes": [s_.get("erreur", "")]}
    return s_["ok"] and r_["Ok"], "\n".join(r_["Lignes"])


def fichiers_agent(mm, nom="DCS.server"):
    inst_ = mm.inst_chemin(nom)
    return (os.path.join(inst_, "Scripts", "Hooks", "readyroom_agent.lua"), os.path.join(inst_, "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua"),
            os.path.join(inst_, "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua"))


# migration depuis un agent 1.0.0 monolithique : MODE et un réglage numérique repris, le reste aux valeurs par défaut
m = Monde()
m.processus()
h_, n_, r_ = fichiers_agent(m)
m.hook_en_place(version="1.0.0", mode="evenements")
t_old = lire(h_).decode("latin-1")
t_old = re.sub(r"(?m)^(\s*CADENCE_SOL\s*=\s*)30", lambda x: x.group(1) + "45", t_old, count=1)
open(h_, "wb").write(t_old.encode("latin-1"))
ok_i, txt = installer_agent(m)
pkt = lire(os.path.join(m.paquet, "readyroom_agent_reglages.lua")).split(b"\n")
rg = lire(r_).split(b"\n") if os.path.exists(r_) else []
dif = [i for i in range(min(len(pkt), len(rg))) if pkt[i] != rg[i]]
ok = (ok_i and len(pkt) == len(rg) and len(dif) == 2 and b'MODE' in rg[dif[0]] and b'"evenements"' in rg[dif[0]] and b"CADENCE_SOL" in rg[dif[1]] and b"= 45," in rg[dif[1]]
      and lire(h_) == lire(os.path.join(m.paquet, "readyroom_agent.lua")) and lire(n_) == lire(os.path.join(m.paquet, "readyroom_agent_noyau.lua"))
      and "MODE, CADENCE_SOL" in txt and "MODE" in txt)
ajoute("chargeur : migration depuis 1.0.0", "agent 1.0.0 monolithique en place (MODE = evenements, CADENCE_SOL = 45) : le chargeur, le noyau et les réglages sont posés ; les réglages du paquet ne diffèrent que par ces deux lignes, repris de l'ancien agent, dites au RÉSULTAT",
       f"Ok {ok_i} ; lignes différentes {len(dif)} ; MODE evenements {b'evenements' in (rg[dif[0]] if dif else b'')} ; RÉSULTAT dit « MODE, CADENCE_SOL » : {'MODE, CADENCE_SOL' in txt}", ok)

# mise à jour 1.3.1 -> 1.3.2 : le noyau est remplacé, le chargeur et les réglages ne sont pas réécrits ; quand ça prend effet
det, ok = [], True
for lg, avant_dcs, attendu in (("fr", 1800, "sera chargé au prochain démarrage de mission"), ("en", 1800, "at the start of the next mission"),
                              ("fr", 2 * H, "sera chargé au prochain démarrage de DCS"), ("en", 2 * H, "at the next start of DCS")):
    mm = Monde(langue=lg)
    mm.processus(("DCS_server", avant_dcs))      # le chargeur est posé il y a 1 h : DCS démarré il y a 30 min l'a lu, démarré il y a 2 h non
    hh, nn, rr_ = fichiers_agent(mm)
    mm.hook_en_place(mode="evenements")
    tn = lire(os.path.join(mm.paquet, "readyroom_agent_noyau.lua")).decode("latin-1").replace('local RR_VERSION = "%s"' % VER_PAQUET, 'local RR_VERSION = "%s"' % VER_SUIV)
    open(os.path.join(mm.paquet, "readyroom_agent_noyau.lua"), "wb").write(tn.encode("latin-1"))
    h_av, r_av, m_h, m_r = lire(hh), lire(rr_), os.stat(hh).st_mtime, os.stat(rr_).st_mtime
    ok_i, txt = installer_agent(mm)
    ok_ = (ok_i and lire(nn) == tn.encode("latin-1") and lire(hh) == h_av and os.stat(hh).st_mtime == m_h and lire(rr_) == r_av and os.stat(rr_).st_mtime == m_r
           and attendu in txt and VER_SUIV in txt and VER_PAQUET in txt and not os.path.exists(nn + ".tmp"))
    if avant_dcs == 1800:
        ok_ = ok_ and "dernier redémarrage" not in txt and "last restart" not in txt
    ok = ok and ok_
    det.append(f"{lg}/{avant_dcs // 60} min : Ok {ok_i}, noyau remplacé {lire(nn) == tn.encode('latin-1')}, chargeur non réécrit {lire(hh) == h_av and os.stat(hh).st_mtime == m_h}, réglages non touchés {lire(rr_) == r_av and os.stat(rr_).st_mtime == m_r}, « {attendu} » {attendu in txt}")
ajoute("chargeur : mise à jour sans réécrire le chargeur", "agent 1.3.1 en place (réglages en MODE evenements), paquet en 1.3.2, DCS en marche : le noyau est remplacé (fichier temporaire puis remplacement, aucun .tmp ne reste), le chargeur et les réglages ne sont ni réécrits ni touchés ; le RÉSULTAT dit que le noyau sera chargé au prochain démarrage de mission si DCS a lu le chargeur (démarré après sa pose), sinon au prochain démarrage de DCS ; en français et en anglais",
       " ; ".join(det), ok)

# l'état : chargeur sans noyau, et le chargeur posé après le démarrage de DCS
m = Monde()
m.processus(("DCS_server", 1800))
hh, nn, rr_ = fichiers_agent(m)
m.hook_en_place()
os.remove(nn)
s_, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
e1 = etat(s_, 0, "agent")
m.hook_en_place()
m.processus(("DCS_server", 2 * H))
s_, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
e2 = etat(s_, 0, "agent")
m.processus(("DCS_server", 1800))
s_, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
e3 = etat(s_, 0, "agent")
ok = (e1["Couleur"] == "orange" and "Noyau" in e1["Titre"] and e2["Couleur"] == "orange" and "edémarrez" in e2["Titre"] and e3["Couleur"] == "vert"
      and any("Chargeur 1" in f and VER_PAQUET in f for f in e3["Faits"]) and any("Réglages" in f for f in e3["Faits"]))
ajoute("chargeur : états", "chargeur sans noyau : orange « Noyau de l'agent absent » ; chargeur posé après le démarrage de DCS : orange « Redémarrez DCS » ; agent complet, DCS démarré après la pose : vert, avec les faits « Chargeur 1 ; noyau 1.1.0 » et « Réglages »",
       f"sans noyau : {e1['Couleur']} ({e1['Titre']}) ; DCS avant : {e2['Couleur']} ({e2['Titre']}) ; complet : {e3['Couleur']} ; faits {e3['Faits'][:4]}", ok)


# le diagnostic à plusieurs instances
m = monde_trois()
m.processus(("DCS_server", 5 * H))
m.hook_en_place("DCS.a")                       # DCS.a : agent du paquet ; DCS.b : 1.0.0
m.config_paquet(adresse="http://127.0.0.1:9" + ROUTE, jeton=JETON, dossier=os.path.join(m.inst_chemin("DCS.a"), "Logs", "ReadyRoom"), saved_games=m.sg)
m.rrlog("rr_a1.rrlog", "envoye", 3 * H, instance="DCS.a")
m.rrlog("rr_a2.rrlog", "sansjoueur", 3 * H, instance="DCS.a")
m.rrlog("rr_b1.rrlog", "envoye", 2 * H, instance="DCS.b")
m.rrlog("rr_b2.rrlog", None, 2 * H, instance="DCS.b")
m.tache()
s3, _ = m.op([{"op": "etats", "instance": "DCS.a"}, {"op": "diagnostic", "instance": "DCS.a"}])
ag3, en3 = etat(s3, 0, "agent"), etat(s3, 0, "envois")
fa, fe = " | ".join(ag3["Faits"]), en3["Faits"]
diag3 = s3["sorties"][1]["r"]["texte"] if s3["ok"] else ""
ok = (s3["ok"] and ("2 instance(s) sur 3 : DCS.a %s, DCS.b 1.0.0" % VER_PAQUET) in fa and ("Pas à la version du paquet (%s) : DCS.b 1.0.0" % VER_PAQUET) in fa
      and ag3["Couleur"] == "orange" and ("d'autres instances" in ag3["Titre"] or "Redémarrez DCS" in ag3["Titre"]) and "version qui tourne (dernier enregistrement) : 0.2.0" in fa
      and any(x.startswith("DCS.a : 1 envoyé(s), 1 écarté(s) sans joueur, 0 refusé(s), 0 en attente") for x in fe)
      and any(x.startswith("DCS.b : 1 envoyé(s), 0 écarté(s) sans joueur, 0 refusé(s), 1 en attente") for x in fe)
      and "DCS.b : 1 envoyé(s)" in diag3 and "Agent présent dans 2 instance(s) sur 3" in diag3)
ajoute("toutes les instances : diagnostic", "trois instances, agent 1.3.1 dans DCS.a et 1.0.0 dans DCS.b, DCS démarré il y a 5 h, le dernier enregistrement de DCS.a (ouvert depuis) dit 0.2.0 ; DCS.a et DCS.b relevées : l'état « Agent (hook) » dit 2 instances sur 3 avec leurs versions, nomme DCS.b (pas à la version du paquet) et passe à l'orange ; il dit aussi la version posée et celle qui tourne ; « Derniers envois » donne une ligne de totaux par instance relevée ; tout cela figure dans le diagnostic",
       f"agent : {ag3['Couleur']} « {ag3['Titre']} » ; faits agent {fa[-400:]} ; faits envois {[x for x in fe if x.startswith('DCS.')]}", ok)

# ================================================================== sonde
srv = serveur()
m = Monde()
mort = port_libre()
ops = [{"op": "sonde", "adresse": srv.adresse, "jeton": JETON},
       {"op": "sonde", "adresse": srv.adresse, "jeton": "FAUX-JETON-DU-BANC"},
       {"op": "sonde", "adresse": f"http://127.0.0.1:{srv.port}/autre", "jeton": JETON},
       {"op": "sonde", "adresse": f"http://127.0.0.1:{mort}{ROUTE}", "jeton": JETON},
       {"op": "sonde", "adresse": "https://rr.example.invalid" + ROUTE, "jeton": JETON}]
t0 = time.monotonic()
s, _ = m.op(ops)
duree = time.monotonic() - t0
JETONS_A_CHERCHER.add("FAUX-JETON-DU-BANC")
det, ok = [], s["ok"]
if s["ok"]:
    v = [x["r"] for x in s["sorties"]]
    etapes = [[(e["Cle"], e["Etat"]) for e in x["Etapes"]] for x in v]
    verdicts = [x["Verdict"] for x in v]
    attendu_v = ["jeton_accepte", "jeton_refuse", "route_absente", "connexion", "nom"]
    cert_na = all(("certificat", "na") in etapes[i] for i in (0, 1, 2))
    arret_conn = [c for c, _ in etapes[3]] == ["nom", "connexion"] and etapes[3][-1] == ("connexion", "ko")
    arret_nom = [c for c, _ in etapes[4]] == ["nom"] and etapes[4][-1] == ("nom", "ko")
    codes = [x["Code"] for x in v[:3]]
    sans_jeton = not any(JETON in e["Texte"] or "FAUX-JETON-DU-BANC" in e["Texte"] for x in v for e in x["Etapes"])
    req_ok = m.verifie_requetes(srv, 3) and not srv.vus
    h_ok = all(rec["entetes"].get("Authorization", "").startswith("Bearer ") and rec["entetes"].get("Content-Type") == "application/gzip" and rec["brut"] == b""
               for rec in srv.recus)
    ok = (verdicts == attendu_v and codes == [422, 401, 404] and cert_na and arret_conn and arret_nom and sans_jeton and req_ok and h_ok)
    det = [f"verdicts {verdicts} ; codes {codes} ; certificat « sans objet » : {cert_na} ; arrêt à la connexion : {arret_conn} ; arrêt au nom : {arret_nom} ; "
           f"{len(srv.recus)} requête(s), rien gardé : {not srv.vus}, ni X-RR-Fichier ni X-RR-Sha256 ni corps : {req_ok and h_ok} ; jeton absent des messages : {sans_jeton} ; durée {duree:.1f} s"]
ajoute("sonde", "faux serveur : bon jeton ; faux jeton ; chemin /autre ; port qui n'écoute pas ; hôte rr.example.invalid : jeton accepté (422), et le faux serveur n'a rien gardé ; jeton refusé ; route absente ; arrêt à la connexion ; arrêt au nom ; certificat « sans objet » partout ; la requête n'a ni X-RR-Fichier ni corps",
       " ; ".join(det) + ("" if s["ok"] else " ; ERREUR " + s.get("erreur", "")), ok)
srv.arreter()

# ================================================================== tâche
m = Monde()
m.ancien_dossier()
ancien_script = os.path.join(m.ancien, "envoi", "readyroom_envoi.ps1")
variantes = [("absente", None), ("ce compte, S4U, ce paquet, 0", {}), ("autre dossier", {"script": ancien_script}), ("autre compte", {"Compte": "AUTRE\\admin"}),
             ("267011", {"DernierResultat": 267011}), ("désactivée", {"Etat": "Disabled"})]
res_t = []
for nom, kw in variantes:
    if kw is None:
        m.monde["tache"] = None
        m.ecrire_monde()
    else:
        m.tache(**kw)
    s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
    res_t.append((nom, etat(s, 0, "tache") if s["ok"] else {"Couleur": "ERREUR", "Titre": s.get("erreur", "")[:60]}))
attendu_t = ["rouge", "vert", "orange", "rouge", "orange", "rouge"]
ajoute("tâche", "absente ; ce compte en S4U, ce paquet, 0 ; autre dossier ; autre compte ; 267011 ; désactivée : rouge ; vert ; orange ; rouge ; orange ; rouge",
       " ; ".join(f"{n} : {e['Couleur']} ({e['Titre']})" for n, e in res_t), [e["Couleur"] for _, e in res_t] == attendu_t)

# la tâche qui tourne (267009) : verte, et tout autre défaut passe devant
res_c = []
for kw in ({}, {"Etat": "Disabled"}, {"script": ancien_script}):
    m.tache(DernierResultat=267009, **kw)
    s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
    res_c.append(etat(s, 0, "tache") if s["ok"] else {"Couleur": "ERREUR", "Titre": s.get("erreur", "")[:60], "Detail": ""})
ok = ([e["Couleur"] for e in res_c] == ["vert", "rouge", "orange"]
      and [e["Titre"] for e in res_c] == [fr_["tache_en_cours"], fr_["tache_desactivee"], fr_["tache_autre"]]
      and res_c[0]["Detail"] == fr_["tache_en_cours_detail"])
ajoute("tâche en cours (1.9.0)", "267009 seul : vert, « c'est normal » ; avec une tâche désactivée : ce défaut, rouge ; avec un autre dossier : ce défaut, orange",
       " ; ".join(f"{e['Couleur']} ({e['Titre']})" for e in res_c) + f" ; détail vert : {res_c[0]['Detail']}", ok)

# ================================================================== envois
m = Monde()
m.rrlog("rr_a.rrlog", "envoye", 5 * H)
m.rrlog("rr_b.rrlog", "envoye", 4 * H)
m.rrlog("rr_c.rrlog", "envoye", 3 * H)
m.rrlog("rr_d.rrlog", "sansjoueur", 3 * H)
m.rrlog("rr_e.rrlog", None, 2 * H, fini=False)
m.journal(["2026-11-26T01:00:00Z\tperiodique\t-\tpasse : debut", "2026-11-26T01:00:01Z\tperiodique\trr_c.rrlog\tenvoye 201",
           "2026-11-26T01:00:02Z\tperiodique\t-\tpasse : fin, envoyes 1, sans joueur 0, refuses 0, echecs 0, en cours 1"])
s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
e1 = etat(s, 0, "envois") if s["ok"] else {"Couleur": "ERREUR", "Titre": "", "Detail": "", "Faits": []}
comptes_ok = any("3 envoyé" in f and "1 écarté" in f and "1 en attente" in f for f in e1["Faits"])
m.journal(["2026-11-26T01:00:00Z\tperiodique\t-\tpasse : debut", "2026-11-26T01:00:01Z\tperiodique\trr_e.rrlog\tjeton refuse 401 : la passe s arrete",
           "2026-11-26T01:00:02Z\tperiodique\t-\tpasse : fin, envoyes 0, sans joueur 0, refuses 0, echecs 0, en cours 0"])
s2, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
e2 = etat(s2, 0, "envois") if s2["ok"] else {"Couleur": "ERREUR", "Titre": ""}
ajoute("envois", "3 .envoye, 1 .sansjoueur, 1 .rrlog sans marqueur de 2 h ; puis le journal finissant par un 401 : orange, comptes justes ; rouge",
       f"{e1['Couleur']} ({e1['Titre']}), comptes justes : {comptes_ok} ; avec le 401 : {e2['Couleur']} ({e2['Titre']})",
       e1["Couleur"] == "orange" and comptes_ok and e2["Couleur"] == "rouge")

# ================================================================== extinction
m = Monde()
res_e = []
m.monde["psscripts"] = os.path.join(m.ctrl, "GroupPolicy", "psscripts.ini")        # fichier absent
m.ecrire_monde()
s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
res_e.append(("absent", etat(s, 0, "extinction")["Couleur"]))
os.makedirs(os.path.join(m.ctrl, "GroupPolicy"))
for nom, cible in (("vers ce paquet", os.path.join(m.paquet, "envoi", "readyroom_envoi.ps1")), ("vers un autre", os.path.join(m.ancien, "envoi", "readyroom_envoi.ps1"))):
    txt = "\r\n[Shutdown]\r\n0CmdLine=" + cible + "\r\n0Parameters=-Mode extinction\r\n"
    with open(m.monde["psscripts"], "wb") as f:
        f.write(b"\xff\xfe" + txt.encode("utf-16-le"))                  # Windows l'ecrit en UTF-16 avec BOM
    s, _ = m.op([{"op": "etats", "instance": "DCS.server"}])
    res_e.append((nom, etat(s, 0, "extinction")["Couleur"]))
ajoute("extinction", "psscripts.ini absent ; posé vers ce paquet ; posé vers un autre : gris ; vert ; orange",
       " ; ".join(f"{n} : {c}" for n, c in res_e), [c for _, c in res_e] == ["gris", "vert", "orange"])

# ================================================================== passe
m = Monde()
m.tache()
anciennes = ["2026-11-26T00:00:00Z\tperiodique\t-\tpasse : debut", "2026-11-26T00:00:01Z\tperiodique\t-\tpasse : fin, envoyes 0, sans joueur 0, refuses 0, echecs 0, en cours 0"]
nouvelles = ["2026-11-26T01:05:00Z\tperiodique\t-\tpasse : debut", "2026-11-26T01:05:02Z\tperiodique\t-\tpasse : fin, envoyes 0, sans joueur 0, refuses 0, echecs 0, en cours 0"]
m.journal(anciennes)
m.monde["passe_lignes"] = nouvelles
m.ecrire_monde()
s, _ = m.op([{"op": "passe"}])
r = s["sorties"][0]["r"] if s["ok"] else {"Ok": False, "Lignes": []}
journalistiques = [l for l in r["Lignes"] if "\t" in l]
lancements = [a for a in m.appels() if a["f"] == "Start-TacheEnvoi"]
ajoute("passe", "la doublure de la tâche ajoute deux lignes au journal : les deux lignes, et elles seules, au résultat",
       f"Ok {r['Ok']} ; lancements de la tâche : {len(lancements)} ; lignes du journal au résultat : {len(journalistiques)} ({'les deux nouvelles' if journalistiques == nouvelles else 'AUTRES'})",
       s["ok"] and r["Ok"] and journalistiques == nouvelles and len(lancements) == 1)

# ---- 1.9.0 (C3) : « Lancer une passe » pendant le canal, avec le vrai script d'envoi
def verrou_libre(chemin):
    try:
        with open(chemin, "ab") as f_:
            fcntl.flock(f_, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f_, fcntl.LOCK_UN)
        return True
    except OSError:
        return False


def attendre(cond, delai=40.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if cond():
            return True
        time.sleep(0.05)
    return False


srv = FauxServeur(jeton=JETON)
srv.demarrer()
srv.regler_ordres(statut=204, retard=25)
m = Monde()
m.maj_libre = True          # la vraie passe écrit ses marqueurs, son verrou, maj\\ et son journal
m.config_paquet(adresse="http://127.0.0.1:%d%s" % (srv.port, ROUTE), etat=False)
envoi_ = os.path.join(m.paquet, "envoi")
module_ = os.path.join(envoi_, "readyroom_ordres.ps1")
t_ = lire(module_).decode("ascii")
for nom_, val_ in (("FinS", 60), ("ReseauFinS", 75)):
    t_, n_ = re.subn(r"(?m)^\$script:Ordres" + nom_ + r" = [0-9.]+", "$script:Ordres%s = %d" % (nom_, val_), t_)
    assert n_ == 1
with open(module_, "wb") as f_:
    f_.write(t_.encode("ascii"))
verrou_, signal_, journal_ = os.path.join(envoi_, "readyroom_envoi.verrou"), os.path.join(envoi_, "readyroom_envoi.ceder"), os.path.join(envoi_, "readyroom_envoi.log")
m.tache(Etat="Running")
m.monde["passe_reelle"] = {"pwsh": PWSH, "script": os.path.join(envoi_, "readyroom_envoi.ps1"), "sortie": os.path.join(m.ctrl, "passe.txt"), "verrou": verrou_}
m.ecrire_monde()
os.makedirs(os.path.join(m.inst_chemin(), "Logs", "ReadyRoom"), exist_ok=True)      # le dossier des enregistrements de la configuration
ancienne = subprocess.Popen([PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(envoi_, "readyroom_envoi.ps1")], cwd=m.cwd, env=m.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
canal_ouvert = attendre(lambda: srv.requetes("GET", "/api/agent/ordres"))
m.rrlog("rr_20261126-030000_N.rrlog", age_s=20 * H)         # posé pendant le canal : seule une passe neuve peut le faire partir
t0 = time.monotonic()
s, _ = m.op([{"op": "passe"}])
duree = time.monotonic() - t0
r = s["sorties"][0]["r"] if s["ok"] else {"Ok": False, "Lignes": []}
textes = [l.split("\t", 3)[3] for l in r["Lignes"] if l.count("\t") >= 3]
parti = os.path.exists(os.path.join(m.inst_chemin(), "Logs", "ReadyRoom", "rr_20261126-030000_N.rrlog.envoye"))
tenu = not verrou_libre(verrou_)            # la passe neuve est dans son canal : la réponse ne l'a pas attendu
open(signal_, "w").close()
attendre(lambda: verrou_libre(verrou_))
ancienne.wait(timeout=60)
srv.arreter()
ok = (canal_ouvert and r["Ok"] and parti and tenu and duree < 25 and textes[:1] == ["passe : debut"] and any(t.startswith("passe : fin, envoyes 1,") for t in textes)
      and textes[-1:] == ["canal ouvert"] and not any("(cede)" in t for t in textes) and fr_["passe_delai"] not in r["Lignes"])
ajoute("passe : pendant le canal d'ordres (1.9.0, C3)", "vrai script d'envoi : la tâche qui tourne cède, puis la passe de l'assistant part ; le résultat dit SA passe (le .rrlog posé pendant le canal part, aucune ligne de la précédente) et répond sans attendre la fin du canal",
       f"canal ouvert avant {canal_ouvert} ; Ok {r['Ok']} ; .rrlog parti {parti} ; canal encore ouvert à la réponse {tenu} ; {duree:.1f} s ; lignes {textes}", ok)

# ---- la tâche ne finit pas : rien n'est lancé, et c'est dit
m = Monde()
m.tache(Etat="Running")
m.journal(anciennes)
m.monde["tache_occupee"] = True
m.monde["passe_lignes"] = nouvelles
m.ecrire_monde()
m.maj_libre = True
signal_p, vu, fini = os.path.join(m.paquet, "envoi", "readyroom_envoi.ceder"), [], threading.Event()


def guette():
    while not fini.is_set() and not vu:
        if os.path.exists(signal_p):
            vu.append(True)
        time.sleep(0.1)


guetteur = threading.Thread(target=guette)
guetteur.start()
t0 = time.monotonic()
s, _ = m.op([{"op": "passe"}])
duree = time.monotonic() - t0
fini.set()
guetteur.join()
r = s["sorties"][0]["r"] if s["ok"] else {"Ok": True, "Lignes": []}
lancements = [a for a in m.appels() if a["f"] == "Start-TacheEnvoi"]
ok = (s["ok"] and not r["Ok"] and r["Lignes"] == [fr_["passe_occupee"]] and not lancements and duree >= 14.5 and bool(vu) and not os.path.exists(signal_p))
ajoute("passe : la tâche ne rend pas la main (1.9.0, C3)", "15 s d'attente avec le signal posé, puis une ligne ; le signal est effacé au renoncement ; aucun lancement, aucune ligne d'une autre passe au résultat",
       f"Ok {r['Ok']} ; lignes {r['Lignes']} ; lancements {len(lancements)} ; signal vu pendant l'attente {bool(vu)}, resté {os.path.exists(signal_p)} ; {duree:.1f} s", ok)

# ================================================================== désinstaller
m = Monde()
inst = m.inst_chemin()
m.tache()
hook = m.hook_en_place()
cfgp = m.config_paquet()
m.rrlog("rr_a.rrlog", "envoye", 5 * H)
m.rrlog("rr_b.rrlog", None, 5 * H)
decoy = os.path.join(inst, "Logs", "ReadyRoom", "notes.txt")
open(decoy, "w").write("a garder\n")
scripts = {f: sha256_fichier(os.path.join(m.paquet, "envoi", f)) for f in ("readyroom_envoi.ps1", "installer_envoi.ps1")}
rrdir = rel(os.path.join(inst, "Logs", "ReadyRoom"), m.racine)
hookrel = rel(hook, m.racine)
cfgrel = rel(cfgp, m.racine)
dir_agent = os.path.join(inst, "Scripts", "ReadyRoom")
agentrel = [rel(os.path.join(dir_agent, f), m.racine) for f in ("readyroom_agent_noyau.lua", "readyroom_agent_reglages.lua")] + [rel(dir_agent, m.racine)]
sauve = os.path.join(m.paquet, "corbeille", "readyroom_agent_reglages.DCS.server.lua")
regl_av = lire(os.path.join(dir_agent, "readyroom_agent_reglages.lua"))
# 1. cases par défaut : tâche et agent
s1, d1 = m.op([{"op": "desinstaller", "instance": "DCS.server"}], supprimables=[re.escape(hookrel)] + [re.escape(x) for x in agentrel])
unreg = [a for a in m.appels() if a["f"] == "Unregister-ScheduledTask"]
hook_retire1 = not os.path.exists(hook) and not os.path.exists(dir_agent) and os.path.exists(sauve) and lire(sauve) == regl_av
cfg_intacte1 = os.path.exists(cfgp)
rr_intacts1 = os.path.exists(os.path.join(inst, "Logs", "ReadyRoom", "rr_a.rrlog")) and os.path.exists(os.path.join(inst, "Logs", "ReadyRoom", "rr_b.rrlog")) \
    and os.path.exists(os.path.join(inst, "Logs", "ReadyRoom", "rr_a.rrlog.envoye"))
ok1 = s1["ok"] and len(unreg) == 1 and hook_retire1 and cfg_intacte1 and rr_intacts1
# 2. les quatre cochées (et l'envoi à l'extinction posé : rappel)
m.monde["psscripts"] = os.path.join(m.ctrl, "psscripts.ini")
with open(m.monde["psscripts"], "wb") as f:
    f.write(b"\xff\xfe" + ("[Shutdown]\r\n0CmdLine=" + os.path.join(m.paquet, "envoi", "readyroom_envoi.ps1") + "\r\n").encode("utf-16-le"))
m.ecrire_monde()
m.hook_en_place()
m.tache()
gardes = os.path.join(m.paquet, "envoi", "readyroom_envoi.ordres")          # les ordres gardés (1.11.0) partent avec la tâche
with open(gardes, "w") as f:
    f.write("o1\trrlog\t2026-12-24T10:00:00Z\n")
s2, d2 = m.op([{"op": "desinstaller", "instance": "DCS.server", "tache": True, "agent": True, "config": True, "enregistrements": True}],
              supprimables=[re.escape(hookrel)] + [re.escape(x) for x in agentrel] + [re.escape(cfgrel), re.escape(rel(gardes, m.racine)), re.escape(rrdir) + r"/rr_[ab]\.rrlog(\.(envoye|sansjoueur|refuse))?"])
r2 = s2["sorties"][0]["r"] if s2["ok"] else {"Lignes": []}
reste = sorted(os.listdir(os.path.join(inst, "Logs", "ReadyRoom")))
intacts = all(sha256_fichier(os.path.join(m.paquet, "envoi", f)) == h for f, h in scripts.items())
ok2 = (s2["ok"] and not os.path.exists(hook) and not os.path.exists(cfgp) and not os.path.exists(gardes) and reste == ["notes.txt"] and intacts
       and any("gpedit.msc" in l for l in r2["Lignes"]) and len([a for a in m.appels() if a["f"] == "Unregister-ScheduledTask"]) == 2)
ajoute("désinstaller", "cases par défaut ; puis les quatre cochées : tâche retirée par -Desinstaller, chargeur, noyau et dossier de l'agent retirés, réglages sauvegardés à l'identique dans corbeille\\ du paquet, configuration et .rrlog intacts ; puis configuration et .rrlog supprimés, les ordres gardés avec la tâche, rien d'autre",
       f"défaut : {len(unreg)} retrait(s) de la tâche par -Desinstaller, agent retiré et réglages sauvegardés {hook_retire1}, configuration intacte {cfg_intacte1}, .rrlog et marqueurs intacts {rr_intacts1} ; "
       f"quatre cochées : 2e retrait de la tâche {len([a for a in m.appels() if a['f'] == 'Unregister-ScheduledTask']) == 2}, configuration retirée {not os.path.exists(cfgp)}, dossier des enregistrements après : {reste}, "
       f"scripts d'envoi intacts : {intacts}, rappel gpedit.msc : {any('gpedit.msc' in l for l in r2['Lignes'])}",
       ok1 and ok2)

# ---- 1.9.0 : désinstaller pendant une passe (addendum 2)
def desinstaller_tache(mm):
    t0_ = time.monotonic()
    s_, _ = mm.op([{"op": "desinstaller", "instance": "DCS.server", "tache": True, "agent": False, "config": False, "enregistrements": False}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": False, "Lignes": [s_.get("erreur", "")]}
    retraits_ = [a for a in mm.appels() if a["f"] == "Unregister-ScheduledTask"]
    return r_, retraits_, time.monotonic() - t0_


srv = FauxServeur(jeton=JETON)
srv.demarrer()
srv.regler_ordres(statut=204, retard=25)
m = Monde()
m.maj_libre = True
m.config_paquet(adresse="http://127.0.0.1:%d%s" % (srv.port, ROUTE), etat=False)
envoi_ = os.path.join(m.paquet, "envoi")
module_ = os.path.join(envoi_, "readyroom_ordres.ps1")
t_ = lire(module_).decode("ascii")
for nom_, val_ in (("FinS", 60), ("ReseauFinS", 75)):
    t_, n_ = re.subn(r"(?m)^\$script:Ordres" + nom_ + r" = [0-9.]+", "$script:Ordres%s = %d" % (nom_, val_), t_)
    assert n_ == 1
with open(module_, "wb") as f_:
    f_.write(t_.encode("ascii"))
verrou_, journal_ = os.path.join(envoi_, "readyroom_envoi.verrou"), os.path.join(envoi_, "readyroom_envoi.log")
m.tache(Etat="Running")
m.monde["passe_reelle"] = {"pwsh": PWSH, "script": os.path.join(envoi_, "readyroom_envoi.ps1"), "sortie": os.path.join(m.ctrl, "passe.txt"), "verrou": verrou_}
m.ecrire_monde()
os.makedirs(os.path.join(m.inst_chemin(), "Logs", "ReadyRoom"), exist_ok=True)
ancienne = subprocess.Popen([PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(envoi_, "readyroom_envoi.ps1")], cwd=m.cwd, env=m.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
canal_ouvert = attendre(lambda: srv.requetes("GET", "/api/agent/ordres"))
r, retraits, duree = desinstaller_tache(m)
appels_av = len(srv.requetes())
time.sleep(4.0)
appels_ap = len(srv.requetes())
code_anc = ancienne.wait(timeout=60)
srv.arreter()
libre = [a["a"].get("VerrouLibre") for a in retraits]
ferme = lire(journal_, "r").strip().splitlines()[-1].split("\t")[-1]
ok = (canal_ouvert and r["Ok"] and libre == [True] and appels_av == appels_ap and code_anc == 0 and ferme == "canal ferme : 1 appels, 0 ordres (cede)"
      and fr_["desinst_passe_en_cours"] not in r["Lignes"])
ajoute("désinstaller : pendant le canal (1.9.0)", "vrai script d'envoi : la passe cède, le verrou est libre au retrait de la tâche, plus aucun appel reçu ensuite, aucune ligne de passe en cours",
       f"canal ouvert avant {canal_ouvert} ; Ok {r['Ok']} ; verrou libre au retrait {libre} ; appels reçus {appels_av} puis {appels_ap} ; passe finie, code {code_anc} ; « {ferme} » ; {duree:.1f} s", ok)

m = Monde()
m.maj_libre = True          # le signal reste : c'est voulu
m.tache(Etat="Running")
m.monde["tache_occupee"] = True
m.ecrire_monde()
signal_d = os.path.join(m.paquet, "envoi", "readyroom_envoi.ceder")
r, retraits, duree = desinstaller_tache(m)
ok = (r["Ok"] and fr_["desinst_passe_en_cours"] == "Une passe était en cours : elle finit seule, en quelques minutes." and r["Lignes"][-1] == fr_["desinst_passe_en_cours"]
      and os.path.exists(signal_d) and len(retraits) == 1 and duree >= 14.5)
ajoute("désinstaller : la passe ne rend pas la main (1.9.0)", "15 s d'attente, puis la tâche est retirée quand même ; le signal reste posé, une ligne le dit, Ok inchangé",
       f"Ok {r['Ok']} ; lignes {r['Lignes']} ; signal resté {os.path.exists(signal_d)} ; retraits {len(retraits)} ; {duree:.1f} s", ok)

cas = []
for nom_c, kw in (("au repos", {}), ("absente", {"Existe": False}), ("illisible", {"Lisible": False})):
    m = Monde()
    m.tache(**kw)
    r, retraits, duree = desinstaller_tache(m)
    pose = os.path.exists(os.path.join(m.paquet, "envoi", "readyroom_envoi.ceder"))
    cas.append((nom_c, not pose and fr_["desinst_passe_en_cours"] not in r["Lignes"] and duree < 12, f"signal {pose} ; lignes {r['Lignes']} ; {duree:.1f} s"))
ajoute("désinstaller : aucune passe (1.9.0)", "tâche au repos, absente ou illisible : ni attente, ni signal, ni ligne",
       " ; ".join(f"{n} : {d}" for n, _, d in cas), all(c[1] for c in cas))

# ================================================================== diagnostic
srv = serveur(jeton=JETON)
m = Monde()
inst = m.inst_chemin()
m.hook_en_place()
m.config_paquet(adresse=srv.adresse, jeton=JETON)
m.tache()
m.rrlog("rr_a.rrlog", "envoye", 3 * H)
m.journal(["2026-11-26T01:00:01Z\tperiodique\trr_a.rrlog\tenvoye 201"])
m.monde["psscripts"] = os.path.join(m.ctrl, "psscripts.ini")
with open(m.monde["psscripts"], "wb") as f:
    f.write(b"\xff\xfe" + ("[Shutdown]\r\n0CmdLine=" + os.path.join(m.paquet, "envoi", "readyroom_envoi.ps1") + "\r\n").encode("utf-16-le"))
m.ecrire_monde()
JETONS_A_CHERCHER.add(JETON)
s, _ = m.op([{"op": "diagnostic", "instance": "DCS.server"}])                       # le geste « Enregistrer le diagnostic » : sans sonde
texte_fen = s["sorties"][0]["r"]["texte"] if s["ok"] else ""
fichier = s["sorties"][0]["r"]["fichier"] if s["ok"] else ""
fichier_txt = lire(fichier, "r") if fichier and os.path.exists(fichier) else ""
s_t, _ = m.op([{"op": "tester"}, {"op": "diagnostic", "instance": "DCS.server"}])    # avec la sonde : elle figure au diagnostic
texte_sonde = s_t["sorties"][1]["r"]["texte"] if s_t["ok"] else ""
assistant_m = os.path.join(m.paquet, "assistant", "assistant.ps1")
env_c = m.env()


def diag_cli(langue):
    p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", assistant_m, "-Diagnostic", "-Compte", COMPTE, "-Langue", langue],
                       cwd=m.cwd, env=env_c, capture_output=True, timeout=300)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


avant = instantane(m.racine)
rc_fr, out_fr, err_fr = diag_cli("fr")
rc_en, out_en, err_en = diag_cli("en")
ecart_cli = differences(avant, instantane(m.racine))
for k, etat_ in ecart_cli.items():
    VIOLATIONS.append(f"[diag] {k} {etat_}")
TEXTE_VU.extend([out_fr, err_fr, out_en, err_en, texte_fen, fichier_txt, texte_sonde])
six = ["Agent (hook)", "Envoi", "Tâche planifiée", "Ready Room", "Derniers envois", "Envoi à l'extinction"]
six_en = ["Agent (hook)", "Upload", "Scheduled task", "Ready Room", "Recent uploads", "Upload at shutdown"]


def norm(t_):
    # addendum 4 : trois passages successifs (geste, -Diagnostic, fichier) : l'age du dernier enregistrement peut changer de minute entre eux (meme masque que la porte « identique a la base »)
    return masques_temps.masquer([l.rstrip() for l in t_.replace("\r\n", "\n").split("\n") if l.strip() and not l.startswith("Date (UTC)")])


meme_texte = bool(norm(out_fr)) and norm(out_fr) == norm(texte_fen) and norm(fichier_txt.lstrip("\ufeff")) == norm(texte_fen)
etats_ok = all(re.search(r"^\[[A-Z]+\] " + re.escape(n) + " : ", out_fr, re.M) for n in six) and all(re.search(r"^\[[A-Z]+\] " + re.escape(n) + " : ", out_en, re.M) for n in six_en)
jeton_ok = all(JETON not in t_ for t_ in (out_fr, err_fr, out_en, err_en, texte_fen, fichier_txt, texte_sonde)) and "Jeton : présent" in out_fr and "Token: present" in out_en
sonde_au_diag = "Dernière liaison testée" in texte_sonde and "jeton" in texte_sonde.lower()
ajoute("diagnostic", "-Diagnostic sur une installation complète, jeton JETON-DU-BANC-123 : code 0 ; les six états ; le jeton ni dans la sortie, ni dans le fichier, ni dans aucun résultat de tout le banc",
       f"code fr {rc_fr}, en {rc_en} ; six états (fr et en) : {etats_ok} ; même texte au geste, à -Diagnostic et au fichier écrit : {meme_texte} ; jeton absent de la sortie, du texte du geste, du fichier et du diagnostic avec sonde : {jeton_ok} ; "
       f"sonde au diagnostic : {sonde_au_diag} ; fichiers touchés par -Diagnostic : {len(ecart_cli)} ; sortie : {len(out_fr.splitlines())} ligne(s)",
       s["ok"] and s_t["ok"] and rc_fr == 0 and rc_en == 0 and etats_ok and meme_texte and jeton_ok and sonde_au_diag and bool(fichier_txt) and not ecart_cli)

srv.arreter()

# ================================================================== diagnostic à distance (1.10.0) : le bouton écrit le fichier suivi du rapport de l'agent, puis propose de l'envoyer (A1, A2)
DIAG_TITRE = "## Ready Room agent diagnostic"
DIAG_UCID = "0123456789abcdef0123456789abcdef"
DIAG_COMPTE, DIAG_MACHINE = "ORDIBANC\\comptesecret", "ORDIBANC"
DIAG_SECRETS = [JETON, DIAG_UCID, "203.0.113.77", "2001:db8::77", "MotDePasse-Seme-1", "comptesecret", "ORDIBANC"]
DIAG_SEMIS = f"joueur {DIAG_UCID} depuis 203.0.113.77 et 2001:db8::77, password=MotDePasse-Seme-1, jeton {JETON}, compte comptesecret sur ORDIBANC"


def monde_diag(adresse, langue="fr", semis=DIAG_SEMIS, **cfg):
    mm = Monde(compte=DIAG_COMPTE, langue=langue)
    mm.monde["machine"]["Machine"] = DIAG_MACHINE
    mm.hook_en_place()
    mm.config_paquet(adresse=adresse, **cfg)
    mm.tache()
    mm.rrlog("rr_a.rrlog", "envoye", 3 * H)
    mm.journal(["2026-11-26T01:00:01Z\tperiodique\t" + semis])
    with open(os.path.join(mm.inst_chemin(), "Logs", "dcs.log"), "a", encoding="utf-8") as f:
        f.write("2026-11-26 01:00:01.000 INFO    READYROOM (Main): [READYROOM] ligne semee : " + semis + "\n")
        f.write("2026-11-26 01:00:02.000 INFO    Scripting: hors agent 203.0.113.99 LIGNE-HORS-AGENT\n")
    mm.ecrire_monde()
    return mm


def geste_diag(mm, reponse):
    """Le bouton « Enregistrer le diagnostic », la boîte répondue : (ligne(s) de résultat, questions posées, texte du fichier, sortie)."""
    so, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "diagnostic", "reponse": reponse}]}])
    obs = so["sorties"][0]["r"]["observations"][0] if so["ok"] else {"resultat": str(so.get("erreur")), "nb_questions": -1}
    fs = sorted(f for f in os.listdir(mm.paquet) if f.startswith("diagnostic_"))
    texte = lire(os.path.join(mm.paquet, fs[-1])).decode("utf-8-sig") if fs else ""
    return obs["resultat"].replace("\r\n", "\n").split("\n"), obs["nb_questions"], texte, so


def recus_diag(srv_):
    return [r for r in srv_.recus if r["chemin"] == "/api/agent/diagnostic"]


def partie_rapport(texte):
    i_ = texte.find(DIAG_TITRE)
    return texte[i_:] if i_ >= 0 else ""


def sans_secret(t_):
    bas = t_.lower()
    return [x for x in DIAG_SECRETS if x.lower() in bas]


JETONS_A_CHERCHER.add(JETON)
tables_d = {"fr": ("Diagnostic écrit dans : ", "Rapport envoyé à la Ready Room.", "Rapport non envoyé ({0}). Le fichier reste sur ce serveur."),
            "en": ("Diagnostics written to: ", "Report sent to the Ready Room.", "Report not sent ({0}). The file stays on this server.")}
# -- « Non » : le fichier a les deux parties, rien ne part ; « Oui » : le seul rapport part, une fois
cas = []
for langue_ in ("fr", "en"):
    ecrit_, envoye_, _ = tables_d[langue_]
    sd = serveur(jeton=JETON)
    md = monde_diag(sd.adresse, langue=langue_)
    res_, nq, txt, _ = geste_diag(md, "non")
    rap = partie_rapport(txt)
    avant_rap = txt[:len(txt) - len(rap)]
    cas.append((f"{langue_} Non : une question, rien ne part", nq == 1 and not recus_diag(sd) and len(res_) == 1 and res_[0].startswith(ecrit_), f"questions {nq} ; requêtes {len(recus_diag(sd))} ; {res_}"))
    cas.append((f"{langue_} : le fichier est celui d'aujourd'hui, suivi du rapport", avant_rap.count("Agent (hook)") >= 1 and "ORDIBANC" in avant_rap and "requested by: assistant" in rap and "## Instance DCS.server" in rap, avant_rap[:80]))
    cas.append((f"{langue_} : aucun secret semé dans le rapport, [masque] à leur place, les seules lignes [READYROOM]", not sans_secret(rap) and "[masque]" in rap and "ligne semee" in rap and "LIGNE-HORS-AGENT" not in rap, str(sans_secret(rap))))
    for f_ in [f for f in os.listdir(md.paquet) if f.startswith("diagnostic_")]:
        os.remove(os.path.join(md.paquet, f_))
    res_, nq, txt, _ = geste_diag(md, "oui")
    r1 = recus_diag(sd)
    h1 = r1[0]["entetes"] if r1 else {}
    corps = r1[0]["brut"].decode("utf-8") if r1 else ""
    cas.append((f"{langue_} Oui : un POST, le seul rapport (celui du fichier, à l'octet)", len(r1) == 1 and r1[0]["methode"] == "POST" and corps == partie_rapport(txt) and corps.startswith(DIAG_TITRE) and not sans_secret(corps),
                f"POST {len(r1)} ; corps {len(corps)} car. ; secrets {sans_secret(corps)}"))
    cas.append((f"{langue_} Oui : les en-têtes du contrat", h1.get("Authorization") == "Bearer " + JETON and h1.get("Content-Type") == "text/plain; charset=utf-8" and h1.get("X-RR-Agent-Origine") == "assistant"
                and h1.get("X-RR-Agent-Version") == "RRA-V" + VER_PAQUET and "X-RR-Agent-Ordre" not in h1, str({k: v for k, v in h1.items() if k != "Authorization"})))
    cas.append((f"{langue_} Oui : la ligne du résultat", res_[1:] == [envoye_], str(res_)))
    sd.arreter()
ajoute("diagnostic à distance : le fichier et l'envoi (A1, A2)", "le bouton écrit la partie d'aujourd'hui puis le rapport filtré ; « Non » : rien ne part ; « Oui » : un POST /api/agent/diagnostic du seul rapport, origine assistant ; aucun secret semé (dcs.log, readyroom_envoi.log) ni dans le rapport écrit ni dans le rapport envoyé",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# -- les refus et les pannes : une ligne, un seul essai, le fichier reste
cas = []
_, _, non_envoye = tables_d["fr"]
for nom_, reglage, motif_ in (("401", {"statut": 401}, "HTTP 401"), ("404", {"statut": 404}, "HTTP 404"), ("413", {"statut": 413}, "HTTP 413"), ("500", {"statut": 500}, "HTTP 500"),
                              ("200 sans identifiant", {"statut": 200, "brut": b"{}"}, "HTTP 200"), ("connexion coupée", {"coupe": True}, None)):
    sd = serveur(jeton=JETON)
    sd.regler_diagnostics(**reglage)
    md = monde_diag(sd.adresse)
    res_, nq, txt, _ = geste_diag(md, "oui")
    if motif_ is None:
        ok_l = len(res_) == 2 and re.fullmatch(re.escape(non_envoye).replace(re.escape("{0}"), r"[A-Za-z]+Exception"), res_[1]) is not None
    else:
        ok_l = res_[1:] == [non_envoye.replace("{0}", motif_)]
    cas.append((nom_, ok_l and nq == 1 and len(recus_diag(sd)) == 1 and bool(partie_rapport(txt)) and not sans_secret("\n".join(res_[1:])), f"{res_[1:]} ; POST {len(recus_diag(sd))}"))
    sd.arreter()
md = monde_diag(f"http://127.0.0.1:{port_libre()}" + ROUTE)
res_, nq, txt, _ = geste_diag(md, "oui")
cas.append(("Ready Room éteinte", nq == 1 and len(res_) == 2 and res_[1].startswith("Rapport non envoyé (") and bool(partie_rapport(txt)), str(res_[1:])))
ajoute("diagnostic à distance : refus et pannes (A2)", "401, 404, 413, 500, 200 sans identifiant, connexion coupée, Ready Room éteinte : « Rapport non envoyé (motif) », un seul essai, le fichier reste",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# -- quand la question n'est pas posée ; "ordres": false ; un rapport qui ne se fait pas
cas = []
for nom_, kw_ in (("sans jeton", {"jeton": None}), ("sans adresse", {"adresse": None}), ("adresse http hors de la machine", {"adresse": "http://ready.example" + ROUTE}),
                  ("adresse avec identifiants", {"adresse": "https://u:p@ready.example" + ROUTE})):
    sd = serveur(jeton=JETON)
    # sans jeton configure, l'assistant ne peut pas le reconnaitre dans un journal : il n'y est pas seme
    md = monde_diag(sd.adresse, semis=DIAG_SEMIS.replace(", jeton " + JETON, "") if kw_.get("jeton", JETON) is None else DIAG_SEMIS)
    md.config_paquet(**{**{"adresse": sd.adresse}, **kw_})
    res_, nq, txt, _ = geste_diag(md, "oui")
    cas.append((nom_, nq == 0 and not recus_diag(sd) and len(res_) == 1 and "requested by: assistant" in txt, f"questions {nq} ; POST {len(recus_diag(sd))} ; {res_}"))
    sd.arreter()
sd = serveur(jeton=JETON)
md = monde_diag(sd.adresse, ordres=False)
res_, nq, txt, _ = geste_diag(md, "oui")
cas.append(("\"ordres\": false coupe l'ordre, pas l'assistant", nq == 1 and len(recus_diag(sd)) == 1 and res_[1:] == [tables_d["fr"][1]] and "ordres: false" in txt, f"questions {nq} ; {res_[1:]}"))
sd.arreter()
sd = serveur(jeton=JETON)
md = monde_diag(sd.adresse)
with open(os.path.join(md.paquet, "envoi", "readyroom_diagnostic.ps1"), "w", encoding="ascii") as f:
    f.write("function {\n")
res_, nq, txt, _ = geste_diag(md, "oui")
cas.append(("module du rapport abîmé : le fichier d'aujourd'hui est écrit, il dit que le rapport manque, pas de question", nq == 0 and not recus_diag(sd) and len(res_) == 1 and "Agent (hook)" in txt
            and re.search(r"## Ready Room agent diagnostic\r?\nnot built: \w+Exception", txt) is not None, f"questions {nq} ; {partie_rapport(txt)[:80]!r}"))
sd.arreter()
ajoute("diagnostic à distance : la question et ses conditions (A2)", "pas de question sans adresse https (ou d'essai sur la machine) et jeton ; \"ordres\": false ne coupe pas l'assistant ; un rapport qui ne se fait pas : le fichier d'aujourd'hui reste écrit, rien ne part",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ================================================================== version 1.3.0 : la mise à jour de l'agent (voyant, réglages, « Mettre à jour », « Revenir »)
from fixtures_maj import module_banc, fichiers_release, zip_release, Release, maj_json  # noqa: E402
from fixtures_maj import sha as sha_hex  # noqa: E402

V_INST, V_NOUV = "RRA-V" + VER_PAQUET, "RRA-V" + VER_SUIV      # addendum 1 (A5) : derivees de maj.json


def iso(delta_s=0):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + delta_s))


def ecrire_etat_maj(mm, **kw):
    e = {"etat": "", "code": "", "detail": "", "heure": "", "dernier_appel": iso(-600), "appel": "ok", "designee_version": "", "designee_sha256": "",
         "designee_mode": "", "designee_maintenant": False, "chargeur_en_attente": False, "heure_install": ""}
    e.update(kw)
    d = os.path.join(mm.paquet, "maj")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "etat.json"), "w", encoding="utf-8") as f:
        json.dump(e, f)


def monde_maj(langue="fr", **kw):
    mm = Monde(langue=langue)
    mm.hook_en_place()
    os.makedirs(os.path.join(mm.inst_chemin(), "Logs", "ReadyRoom"), exist_ok=True)      # le dossier des enregistrements de la configuration existe
    mm.config_paquet(**kw)
    mm.tache()
    mm.processus(("DCS_server", 2 * H))
    return mm


def voyant(langue, processus=None, **etat):
    mm = monde_maj(langue)
    if processus is not None:
        mm.processus(*processus)
    if etat is not None and etat != {"aucun": True}:
        ecrire_etat_maj(mm, **etat)
    s_, _ = mm.op([{"op": "maj_etat"}])
    e = s_["sorties"][0]["r"]
    return (e["Couleur"], e["Titre"], e["Detail"], e["Faits"])


cas = []
for nom, kw, att in (
        ("a jour", dict(etat="a-jour", designee_version=V_INST), "vert"),
        ("disponible", dict(etat="disponible", designee_version=V_NOUV, designee_sha256="a" * 64), "orange"),
        ("echec", dict(etat="echec", code="sha", detail="archive refusee", designee_version=V_NOUV), "rouge"),
        ("manuelle", dict(etat="manuelle", code="tache", detail="la tache change", designee_version=V_NOUV), "rouge"),
        ("rien designe", dict(etat="a-jour", designee_version=""), "gris"),
        ("la Ready Room ne connait pas l'appel", dict(etat="a-jour", appel="404"), "gris"),
        ("installee, noyau seul", dict(etat="installee", designee_version=V_NOUV, heure_install=iso(-300), chargeur_en_attente=False), "vert"),
        ("installee, chargeur change, DCS demarre avant", dict(etat="installee", designee_version=V_NOUV, heure_install=iso(-300), chargeur_en_attente=True), "orange"),
):
    r_fr = voyant("fr", **kw)
    r_en = voyant("en", **kw)
    ok_ = r_fr[0] == att and r_en[0] == att and r_fr[1] and r_en[1] and r_fr[1] != r_en[1]
    cas.append((nom, ok_, f"{r_fr[0]} « {r_fr[1]} » / {r_en[0]} « {r_en[1]} »"))
# DCS demarre APRES la pose du chargeur : vert
r_ = voyant("fr", processus=[("DCS_server", 60)], etat="installee", designee_version=V_NOUV, heure_install=iso(-300), chargeur_en_attente=True)
cas.append(("installee, chargeur change, DCS demarre apres", r_[0] == "vert", f"{r_[0]} « {r_[1]} »"))
# jamais appele : gris, avec les deux faits (version installee, reglages)
mm = monde_maj()
s_, _ = mm.op([{"op": "maj_etat"}])
e_ = s_["sorties"][0]["r"]
cas.append(("jamais appele", e_["Couleur"] == "gris" and any(V_INST in f for f in e_["Faits"]) and any("prevenir" in f or "prévenir" in f for f in e_["Faits"]), f"{e_['Couleur']} {e_['Faits']}"))
# paquet sans maj.json : gris
mm = monde_maj()
os.remove(os.path.join(mm.paquet, "maj.json"))
s_, _ = mm.op([{"op": "maj_etat"}])
cas.append(("sans maj.json", s_["sorties"][0]["r"]["Couleur"] == "gris", s_["sorties"][0]["r"]["Titre"]))
# aucun appel reseau : la sonde du banc n'a rien recu (aucun serveur lance, une adresse morte) ; le 7e voyant est dans la liste des etats
mm = monde_maj()
ecrire_etat_maj(mm, etat="a-jour", designee_version=V_INST)
s_, _ = mm.op([{"op": "etats", "instance": "DCS.server"}])
cles = [e["Cle"] for e in s_["sorties"][0]["r"]]
cas.append(("sept voyants, « maj » en dernier", cles == ["agent", "envoi", "tache", "rr", "envois", "extinction", "maj"], str(cles)))
ajoute("mise à jour : voyant", "le voyant « Mise à jour » (7e ligne), lu de maj\\ sans appel réseau : vert à jour, orange disponible (ou installée avec un chargeur changé tant que DCS n'a pas redémarré), rouge échec ou manuelle, gris si la Ready Room ne désigne rien ou ne connaît pas l'appel, jamais appelé ou paquet sans maj.json ; titres différents en français et en anglais",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- version 1.3.2, V1 : sous pilotage Manuel, le voyant « Mise à jour » est vert (rien à faire sur le serveur)
RANG_ = {"vert": 0, "gris": 1, "orange": 2, "rouge": 3}
cas = []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    for pil in (True, False):
        for mode_rr in ("", "prevenir", "automatique"):
            for code in ("", "retour"):
                mm = monde_maj(lg, maj_pilotage=pil, maj_mode="prevenir")
                ecrire_etat_maj(mm, etat="disponible", code=code, designee_version=V_NOUV, designee_sha256="a" * 64, designee_mode=mode_rr)
                s_, _ = mm.op([{"op": "etats", "instance": "DCS.server"}])
                ets = s_["sorties"][0]["r"]
                m_ = next(x for x in ets if x["Cle"] == "maj")
                att = "vert" if (pil and mode_rr == "prevenir" and code == "") else "orange"
                ok_ = m_["Couleur"] == att
                if att == "vert":
                    ok_ = ok_ and m_["Titre"] == T_["maj_pilote_disponible"].replace("{0}", V_NOUV) and m_["Detail"] == T_["maj_pilote_disponible_detail"].replace("{0}", V_INST) \
                        and any(V_NOUV in f for f in m_["Faits"])
                else:
                    ok_ = ok_ and m_["Titre"] == T_["maj_disponible"].replace("{0}", V_NOUV)
                # le résumé de tête (le pire des sept voyants) : le voyant « Mise à jour » vert ne le monte pas ; orange, il le monte au moins à orange
                autres = [x["Couleur"] for x in ets if x["Cle"] != "maj"]
                pire_tous = max((x["Couleur"] for x in ets), key=lambda c: RANG_[c])
                pire_autres = max(autres, key=lambda c: RANG_[c])
                ok_ = ok_ and (pire_tous == pire_autres if att == "vert" else RANG_[pire_tous] >= RANG_["orange"])
                cas.append((f"{lg} pilotage {pil} mode RR {mode_rr!r} code {code!r}", ok_, f"{m_['Couleur']} (attendu {att}) « {m_['Titre']} » ; pire {pire_tous}/{pire_autres}"))
# le résumé de tête vert quand tous les autres voyants le sont : le monde du banc n'a pas d'envoi en place (gris/orange) ; la règle est celle de Get-Pire (rang) sur les couleurs
cas.append(("résumé de tête : vert + vert = vert, vert + orange = orange (rang de Get-Pire)", max(["vert", "vert"], key=lambda c: RANG_[c]) == "vert" and max(["vert", "orange"], key=lambda c: RANG_[c]) == "orange"))
ajoute("mise à jour : voyant vert sous pilotage Manuel (V1)", "état « disponible » : le voyant « Mise à jour » est vert, « Pilotée par la Ready Room : <version> disponible » / « Managed by the Ready Room: <version> available », détail « rien à faire ici », seulement pour (maj_pilotage vrai, designee_mode prevenir, code vide) ; orange pour les onze autres combinaisons de la matrice (pilotage vrai/faux x designee_mode vide/prevenir/automatique x code vide/retour), FR et EN ; le résumé de tête suit",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2] if len(c) > 2 else '') for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- version 1.3.2, V2 : la mention à côté de la liste grisée dit « manuel » pour prevenir
cas = []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    for dm, att in (("prevenir", T_["maj_pilote_mention_mode"].replace("{0}", T_["maj_pilote_mode_manuel"])), ("automatique", T_["maj_pilote_mention_mode"].replace("{0}", T_["maj_mode_automatique"]))):
        mm = monde_maj(lg, maj_pilotage=True)
        ecrire_etat_maj(mm, etat="a-jour", designee_version=V_INST, designee_mode=dm)
        s_, _ = mm.op([{"op": "mention"}])
        got = s_["sorties"][0]["r"] if s_["ok"] else None
        cas.append((f"{lg} {dm}", got == att, f"{got!r} (attendu {att!r})"))
    cas.append((f"{lg} libellés de la liste locale inchangés", T_["maj_mode_prevenir"] == ("prévenir" if lg == "fr" else "notify") and T_["maj_mode_automatique"] == ("automatique" if lg == "fr" else "automatic")))
    cas.append((f"{lg} formulation", T_["maj_pilote_mode_manuel"] == ("manuel" if lg == "fr" else "manual")))
ajoute("mise à jour : la mention dit « manuel » (V2)", "designee_mode prevenir : « décidé par la Ready Room : manuel » / « decided by the Ready Room: manual » ; automatique : inchangé ; les libellés de la liste locale (maj_mode_prevenir, maj_mode_automatique) ne changent pas, FR et EN",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2] if len(c) > 2 else '') for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- les réglages : maj_mode et maj_pilotage, sans toucher au reste de la configuration
mm = monde_maj(saved_games=None, purge_jours=45)
cfg0 = json.load(open(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json"), encoding="utf-8"))
s_, d_ = mm.op([{"op": "maj_reglages_lire"}, {"op": "maj_reglages_ecrire", "mode": "automatique", "pilotage": True}, {"op": "maj_reglages_lire"},
                {"op": "maj_reglages_ecrire", "mode": "toujours", "pilotage": False}, {"op": "maj_reglages_lire"},
                {"op": "maj_reglages_ecrire", "mode": "prevenir", "pilotage": False}, {"op": "maj_reglages_lire"}])
cfg1 = json.load(open(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json"), encoding="utf-8"))
r_ = [x["r"] for x in s_["sorties"]]
garde = all(cfg1.get(k) == cfg0.get(k) for k in ("adresse", "jeton", "dossier", "purge_jours"))
ok = (s_["ok"] and r_[0] == {"Mode": "prevenir", "Pilotage": False} and r_[1]["Ok"] and r_[2] == {"Mode": "automatique", "Pilotage": True}
      and not r_[3]["Ok"] and r_[4] == {"Mode": "automatique", "Pilotage": True} and r_[5]["Ok"] and r_[6] == {"Mode": "prevenir", "Pilotage": False}
      and garde and cfg1.get("maj_mode") == "prevenir" and cfg1.get("maj_pilotage") is False)
# sans configuration : refus clair, aucun fichier cree
mm2 = monde_maj()
os.remove(os.path.join(mm2.paquet, "envoi", "readyroom_envoi.json"))
s2, d2 = mm2.op([{"op": "maj_reglages_ecrire", "mode": "automatique", "pilotage": True}])
ok_sans = (not s2["sorties"][0]["r"]["Ok"]) and not os.path.exists(os.path.join(mm2.paquet, "envoi", "readyroom_envoi.json"))
ajoute("mise à jour : réglages", "maj_mode (prevenir | automatique) et maj_pilotage s'écrivent dans readyroom_envoi.json, le reste de la configuration (adresse, jeton, dossier, purge) reste ; sans ces clés : prevenir et pilotage non ; un mode inconnu est refusé, sans configuration le refus est clair et rien n'est créé",
       f"lire/écrire/relire : {[x for x in r_]} ; reste de la configuration gardé : {garde} ; sans configuration refusé : {ok_sans}", ok and ok_sans)


# ---- « Mettre à jour » et « Revenir à la version précédente »
def monde_release(langue="fr", rel_kw=None, designation=True, sha_faux=False, **cfg):
    s_ = serveur()
    mm = monde_maj(langue, **cfg)
    mm.maj_libre = True
    mm.env_extra = {}
    rel = Release(V_NOUV, s_.port, **(rel_kw or {}))
    s_.servir(rel.chemin, rel.zip)
    with open(os.path.join(mm.paquet, "envoi", "readyroom_maj.ps1"), "wb") as f:
        f.write(module_banc(s_.port, "https", ("127.0.0.1",)))
    if designation:
        ecrire_etat_maj(mm, etat="disponible", designee_version=V_NOUV, designee_sha256=("0" * 64 if sha_faux else rel.sha), designee_mode="prevenir")
    return mm, s_, rel


mm, s_, rlz = monde_release()
mm.hook_en_place()
noyau0 = lire(os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua"))
reg_p = os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua")
with open(reg_p, "ab") as f:
    f.write(b"\n-- reglage de l'administrateur\n")
reg0 = lire(reg_p)
hook0 = lire(os.path.join(mm.inst_chemin(), "Scripts", "Hooks", "readyroom_agent.lua"))
cfg0 = lire(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json"))
mj0 = lire(os.path.join(mm.paquet, "maj.json"))
snap0 = instantane(mm.racine)
sortie_, diff_, brut_ = mm.jouer([{"op": "mettre_a_jour"}, {"op": "maj_etat"}, {"op": "precedente"}, {"op": "revenir"}, {"op": "maj_etat"}, {"op": "precedente"}])
r_ = [x["r"] for x in sortie_["sorties"]] if sortie_["ok"] else []
noyau_inst = os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")
# l'etat intermediaire (apres l'installation, avant le retour) est relu d'un second jeu : on le rejoue pour le mesurer
mm_b, s_b, rlz_b = monde_release()
mm_b.hook_en_place()
reg_pb = os.path.join(mm_b.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_reglages.lua")
with open(reg_pb, "ab") as f:
    f.write(b"\n-- reglage de l'administrateur\n")
reg0b = lire(reg_pb)
cfg0b = lire(os.path.join(mm_b.paquet, "envoi", "readyroom_envoi.json"))
sortie_b, _, _ = mm_b.jouer([{"op": "mettre_a_jour"}, {"op": "maj_etat"}, {"op": "precedente"}])
rb = [x["r"] for x in sortie_b["sorties"]] if sortie_b["ok"] else []
noyau_b = lire(os.path.join(mm_b.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua"))
ok_inst = (rb and rb[0]["Ok"] and noyau_b == rlz_b.fichiers["readyroom_agent_noyau.lua"]
           and lire(os.path.join(mm_b.paquet, "maj.json")) == rlz_b.fichiers["maj.json"]
           and rb[2]["Existe"] and rb[1]["Couleur"] in ("vert", "orange")
           and lire(reg_pb) == reg0b and lire(os.path.join(mm_b.paquet, "envoi", "readyroom_envoi.json")) == cfg0b
           and not [k for k in instantane(mm_b.racine) if k.endswith(".tmp")])
ok_ret = bool(r_) and r_[0]["Ok"] and r_[3]["Ok"]
retour_octets = (lire(noyau_inst) == noyau0 and lire(reg_p) == reg0 and lire(os.path.join(mm.inst_chemin(), "Scripts", "Hooks", "readyroom_agent.lua")) == hook0
                 and lire(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")) == cfg0 and lire(os.path.join(mm.paquet, "maj.json")) == mj0)
etat_fin = r_[4] if len(r_) > 4 else {}
ok_fin = etat_fin.get("Couleur") == "orange"       # la version quittee reste designee : « disponible », jamais reinstallee d'elle-meme
ajoute("mise à jour : Mettre à jour", "« Mettre à jour » installe la version désignée (SHA-256, ouverture, pose) : le noyau de l'instance et le paquet sont remplacés, les réglages et readyroom_envoi.json intacts à l'octet, maj\\precedente\\ existe, aucun .tmp ne reste, le voyant n'est plus orange « disponible »",
       f"Ok {rb and rb[0]['Ok']} ; noyau de l'instance remplacé : {noyau_b == rlz_b.fichiers['readyroom_agent_noyau.lua']} ; lignes : {rb and rb[0]['Lignes'][:3]} ; voyant {rb and rb[1]['Couleur']} ; précédente {rb and rb[2]['Existe']}" + ("" if sortie_b["ok"] else " ; ERREUR " + sortie_b.get("erreur", "")), bool(ok_inst))
ajoute("mise à jour : Revenir", "« Revenir à la version précédente » rend à l'octet le noyau de l'instance, le chargeur, maj.json et les fichiers du paquet (jamais les réglages, ni readyroom_envoi.json) ; la version quittée reste désignée : le voyant devient orange « disponible », sans réinstallation d'elle-même",
       f"installer puis revenir : Ok {ok_ret} ; noyau, réglages, chargeur, configuration, maj.json identiques à l'octet : {retour_octets} ; voyant final {etat_fin.get('Couleur')} « {etat_fin.get('Titre')} » ; lignes {r_[3]['Lignes'][:2] if len(r_) > 3 else None}", bool(ok_ret and retour_octets and ok_fin))
s_.arreter()
s_b.arreter()

# ---- refus et échecs : SHA-256 faux, rien de désigné, déjà à jour, aucune précédente ; la tâche qui change
cas = []
mm, s_, rlz = monde_release(sha_faux=True)
mm.hook_en_place()
snap = {k: v for k, v in instantane(mm.racine).items() if "/maj/" not in k}
s_o, d_o, _ = mm.jouer([{"op": "mettre_a_jour"}, {"op": "maj_etat"}])
r_ = [x["r"] for x in s_o["sorties"]]
snap_a = {k: v for k, v in instantane(mm.racine).items() if "/maj/" not in k}
cas.append(("SHA-256 faux", s_o["ok"] and not r_[0]["Ok"] and snap == snap_a and r_[1]["Couleur"] == "rouge", f"Ok {r_[0]['Ok']} ; rien remplacé {snap == snap_a} ; voyant {r_[1]['Couleur']} ; {r_[0]['Lignes'][-1:]}"))
s_.arreter()
mm = monde_maj()
mm.maj_libre = True
s_o, _, _ = mm.jouer([{"op": "mettre_a_jour"}, {"op": "revenir"}])
r_ = [x["r"] for x in s_o["sorties"]]
cas.append(("rien de désigné, aucune précédente", s_o["ok"] and r_[0]["Refus"] and r_[1]["Refus"], f"refus {r_[0]['Refus']}, {r_[1]['Refus']}"))
mm = monde_maj()
mm.maj_libre = True
ecrire_etat_maj(mm, etat="a-jour", designee_version=V_INST, designee_sha256="b" * 64)
s_o, d_o, _ = mm.jouer([{"op": "mettre_a_jour"}])
r_ = [x["r"] for x in s_o["sorties"]]
cas.append(("déjà à la version désignée", s_o["ok"] and r_[0]["Ok"] and not [k for k in d_o if "/maj/precedente" in k], f"Ok {r_[0]['Ok']} ; {r_[0]['Lignes'][:1]}"))
# la tache change : l'assistant la reenregistre (le chargeur d'installer_envoi.ps1 passe par les doublures du planificateur)
mm, s_, rlz = monde_release(rel_kw={"tache": 2})
mm.hook_en_place()
s_o, _, brut_t = mm.jouer([{"op": "mettre_a_jour"}, {"op": "maj_etat"}])
r_ = [x["r"] for x in s_o["sorties"]] if s_o["ok"] else []
reg_t = [a for a in mm.appels() if a["f"] == "Register-ScheduledTask"]
cas.append(("la tâche change : réenregistrée", bool(r_) and r_[0]["Ok"] and len(reg_t) >= 1 and rlz.fichiers["maj.json"] == lire(os.path.join(mm.paquet, "maj.json")),
            f"Ok {r_ and r_[0]['Ok']} ; Register-ScheduledTask {len(reg_t)} ; lignes {r_ and r_[0]['Lignes'][-2:]}" + ("" if s_o["ok"] else " ; ERREUR " + s_o.get("erreur", ""))))
s_.arreter()
# en anglais : les lignes du résultat sont en anglais
mm, s_, rlz = monde_release(langue="en", sha_faux=True)
mm.hook_en_place()
s_o, _, _ = mm.jouer([{"op": "mettre_a_jour"}])
t_en = " ".join(s_o["sorties"][0]["r"]["Lignes"]) if s_o["ok"] else ""
cas.append(("résultat en anglais", bool(t_en) and not re.search(r"[éèàù]|Mise à jour|installation impossible", t_en), t_en[:160]))
s_.arreter()
ajoute("mise à jour : refus et échecs", "SHA-256 faux : rien n'est remplacé, voyant rouge ; rien de désigné ou aucune précédente : refus clair sans rien écrire ; déjà à la version désignée : rien à faire ; la révision de la tâche change : l'assistant la réenregistre ; le résultat est en anglais quand la fenêtre l'est",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ================================================================== étape 3 : les constats de la relecture, côté assistant
def ecrire(chemin, octets):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "wb") as f:
        f.write(octets)


def poser_precedente(mm, ancien=b"-- ancien noyau\n", cible=None, sauv="f/0001", rel_paquet=None, marqueur=False):
    """Une maj\\precedente\\ ecrite a la main (un noyau d'instance, et si on le demande un fichier du paquet) ; un marqueur encours si on le demande."""
    d = os.path.join(mm.paquet, "maj", "precedente")
    os.makedirs(os.path.join(d, "f"), exist_ok=True)
    cible = cible or os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")
    entrees = [{"zone": "instance", "role": "noyau", "rel": "", "cible": cible, "ecrit": True, "sauvegarde": sauv}]
    with open(os.path.join(d, "f", "0001"), "wb") as f:
        f.write(ancien)
    if rel_paquet:
        entrees.append({"zone": "paquet", "role": "paquet", "rel": rel_paquet, "cible": "", "ecrit": True, "sauvegarde": "f/0002"})
        with open(os.path.join(d, "f", "0002"), "wb") as f:
            f.write(b"ancien contenu\n")
    with open(os.path.join(d, "manifeste.json"), "w", encoding="utf-8") as f:
        json.dump({"version_avant": "RRA-V1.2.0", "date": "2026-12-01T00:00:00Z", "entrees": entrees}, f)
    if marqueur:
        with open(os.path.join(mm.paquet, "maj", "encours"), "w", encoding="utf-8") as f:
            json.dump({"dossier": "precedente", "heure": "2026-12-13T20:00:00Z"}, f)


# ---- constat 1 : « Revenir » refuse un manifeste hors forme (tout, sans rien ecrire), l'etat devient echec
cas = []
for nom, kw in (("cible hors des Saved Games", {"cible": "@HORS@"}), ("sauvegarde ../", {"sauv": "../../x"}), ("fichier du paquet ..", {"rel_paquet": "../evil.txt"}),
                ("fichier protégé du paquet", {"rel_paquet": "envoi/readyroom_envoi.json"}), ("cible : un autre fichier", {"cible": "@AUTRE@"})):
    mm = monde_maj()
    mm.maj_libre = True
    kw = dict(kw)
    if kw.get("cible") == "@HORS@":
        kw["cible"] = os.path.join(mm.racine, "ailleurs", "DCS.x", "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")
    if kw.get("cible") == "@AUTRE@":
        kw["cible"] = os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "autre.lua")
    poser_precedente(mm, **kw)
    ecrire_etat_maj(mm, etat="a-jour", designee_version=V_INST)
    noyau_p = os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")
    avant = {k: v for k, v in instantane(mm.racine).items() if "/maj/" not in k}
    s_o, d_o, _ = mm.jouer([{"op": "revenir"}, {"op": "maj_etat"}])
    r_ = [x["r"] for x in s_o["sorties"]] if s_o["ok"] else []
    apres = {k: v for k, v in instantane(mm.racine).items() if "/maj/" not in k}
    e_ = json.load(open(os.path.join(mm.paquet, "maj", "etat.json"), encoding="utf-8")) if os.path.exists(os.path.join(mm.paquet, "maj", "etat.json")) else {}
    cas.append((nom, bool(r_) and not r_[0]["Ok"] and avant == apres and e_.get("etat") == "echec" and e_.get("code") == "precedente" and r_[1]["Couleur"] == "rouge"
                and not os.path.exists(os.path.join(mm.paquet, "maj", "encours")), f"Ok {r_ and r_[0]['Ok']} ; voyant {r_ and r_[1].get('Couleur')} ; encours {os.path.exists(os.path.join(mm.paquet, 'maj', 'encours'))} ; rien d'écrit {avant == apres} ; état {e_.get('etat')}/{e_.get('code')}"))
mm = monde_maj()
mm.maj_libre = True
poser_precedente(mm, ancien=b"-- le noyau d'avant\n")
s_o, d_o, _ = mm.jouer([{"op": "revenir"}])
r_ = [x["r"] for x in s_o["sorties"]] if s_o["ok"] else []
cas.append(("témoin : manifeste valide", bool(r_) and r_[0]["Ok"] and lire(os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")) == b"-- le noyau d'avant\n", f"Ok {r_ and r_[0]['Ok']}"))
ajoute("mise à jour : Revenir, manifeste hors forme (constat 1)", "« Revenir à la version précédente » refuse tout un manifeste de maj\\precedente\\ dont une entrée est hors forme (cible hors des dossiers Saved Games que l'assistant reconnaît, sauvegarde ../, fichier du paquet en .. ou protégé, autre fichier que le noyau ou le chargeur) : rien n'est écrit, l'état devient echec (« precedente ») et le voyant est rouge ; un manifeste valide se rend",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- constat 3 : les reglages s'ecrivent sans reformater le reste du texte
cas = []
mm = monde_maj()
inst_log = os.path.join(mm.inst_chemin(), "Logs", "ReadyRoom")
os.makedirs(inst_log, exist_ok=True)
orig = ('{\r\n  "adresse":   %s,\r\n\t"jeton"  :%s ,\r\n  "dossier": %s,\r\n  "saved_games": %s,\r\n  "purge_jours" : 45.0,\r\n  "stable_min":15\r\n}\r\n'
        % (json.dumps("http://127.0.0.1:9/api/agent/rrlog"), json.dumps(JETON), json.dumps(inst_log).replace("/", "\\/"), json.dumps(mm.sg))).encode("utf-8")
orig = b"\xef\xbb\xbf" + orig
cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
ecrire_octets = open(cfg_p, "wb")
ecrire_octets.write(orig)
ecrire_octets.close()
s_o, _, _ = mm.jouer([{"op": "maj_reglages_ecrire", "mode": "automatique", "pilotage": True}])
r_ = s_o["sorties"][0]["r"] if s_o["ok"] else {"Ok": False}
res1 = lire(cfg_p)
base = orig.decode("utf-8").rstrip()
attendu1 = (base[:-1].rstrip() + ',\r\n  "maj_mode": "automatique",\r\n  "maj_pilotage": true\r\n}\r\n').encode("utf-8")
cas.append(("ajout des deux clés : le reste à l'octet", r_["Ok"] and res1 == attendu1, f"Ok {r_['Ok']} ; différence au {next((i for i, (a, b) in enumerate(zip(res1, attendu1)) if a != b), None)}e octet ; tailles {len(res1)}/{len(attendu1)}"))
s_o, _, _ = mm.jouer([{"op": "maj_reglages_ecrire", "mode": "prevenir", "pilotage": False}])
r_ = s_o["sorties"][0]["r"] if s_o["ok"] else {"Ok": False}
res2 = lire(cfg_p)
attendu2 = attendu1.replace(b'"automatique"', b'"prevenir"').replace(b": true", b": false")
cas.append(("remplacement des valeurs en place", r_["Ok"] and res2 == attendu2, f"Ok {r_['Ok']} ; tailles {len(res2)}/{len(attendu2)}"))
cas.append(("aucun fichier temporaire ne reste", not os.path.exists(cfg_p + ".tmp"), ""))
# une configuration qui ne se valide pas apres l'ecriture (le dossier n'existe plus) : l'original reste, rien de temporaire
shutil.rmtree(inst_log)
avant_b = lire(cfg_p)
s_o, _, _ = mm.jouer([{"op": "maj_reglages_ecrire", "mode": "automatique", "pilotage": True}])
r_ = s_o["sorties"][0]["r"] if s_o["ok"] else {"Ok": True}
cas.append(("configuration invalide : refusée, l'original intact", not r_["Ok"] and lire(cfg_p) == avant_b and not os.path.exists(cfg_p + ".tmp"), f"Ok {r_['Ok']} ; {r_.get('Lignes', [''])[-1:]}"))
# un JSON d'origine qui ne se lit pas : rien n'est ecrit
ecrire(cfg_p, b"{pas du json")
s_o, _, _ = mm.jouer([{"op": "maj_reglages_ecrire", "mode": "automatique", "pilotage": True}])
r_ = s_o["sorties"][0]["r"] if s_o["ok"] else {"Ok": True}
cas.append(("original illisible : rien d'écrit", not r_["Ok"] and lire(cfg_p) == b"{pas du json" and not os.path.exists(cfg_p + ".tmp"), f"Ok {r_['Ok']}"))
ajoute("mise à jour : réglages sans reformater (constat 3)", "maj_mode et maj_pilotage s'écrivent par insertion ou remplacement de leur seule valeur dans le texte de readyroom_envoi.json (BOM, fins de ligne CRLF, espacement, chemins échappés, nombres : tout le reste est identique à l'octet) ; le nouveau texte est écrit à côté (.json.tmp), validé par Get-ConfigurationEnvoi, puis seulement remplacé ; une configuration invalide ou un original illisible : rien n'est écrit, aucun .tmp ne reste",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- constat 4 : le voyant dit la version minimale de .NET ; constat 7 : une pose interrompue se voit
cas = []
for rel_dn, att in ((461000, "rouge"), (394802, "rouge"), (461808, "vert"), (528040, "vert")):
    mm = monde_maj()
    ecrire_etat_maj(mm, etat="a-jour", designee_version=V_INST)
    mm.monde["dotnet_release"] = rel_dn
    mm.ecrire_monde()
    for lg in ("fr", "en"):
        mm.langue = lg
        s_o, _, _ = mm.jouer([{"op": "maj_etat"}])
        e_ = s_o["sorties"][0]["r"]
        cas.append((f".NET release {rel_dn} ({lg})", e_["Couleur"] == att and ((".NET Framework 4.7.2" in e_["Titre"]) == (att == "rouge")), f"{e_['Couleur']} « {e_['Titre']} »"))
mm = monde_maj()
ecrire_etat_maj(mm, etat="a-jour", designee_version=V_INST)
ecrire(os.path.join(mm.paquet, "maj", "encours"), b"{}")
s_o, _, _ = mm.jouer([{"op": "maj_etat"}])
e_ = s_o["sorties"][0]["r"]
cas.append(("pose interrompue : voyant rouge", e_["Couleur"] == "rouge" and "nterrompue" in e_["Titre"], f"{e_['Couleur']} « {e_['Titre']} »"))
ajoute("mise à jour : voyant .NET et pose interrompue (constats 4 et 7)", "si le registre dit un .NET Framework antérieur à 4.7.2 (Release < 461808), le voyant « Mise à jour » est rouge et dit « .NET Framework 4.7.2 ou plus requis » (fr et en) ; à partir de 4.7.2 rien ne change ; un marqueur maj\\encours qui subsiste rend le voyant rouge « Pose interrompue »",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- constat 7 par l'assistant : la reprise se fait avant « Revenir » / « Mettre a jour »
mm = monde_maj()
mm.maj_libre = True
poser_precedente(mm, ancien=b"-- noyau d'avant la pose\n", marqueur=True)
noyau_p = os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")
with open(noyau_p, "wb") as f:
    f.write(b"-- a moitie pose\n")
s_o, _, _ = mm.jouer([{"op": "revenir"}, {"op": "maj_etat"}])
r_ = [x["r"] for x in s_o["sorties"]] if s_o["ok"] else []
e_ = json.load(open(os.path.join(mm.paquet, "maj", "etat.json"), encoding="utf-8")) if os.path.exists(os.path.join(mm.paquet, "maj", "etat.json")) else {}
ok = (bool(r_) and lire(noyau_p) == b"-- noyau d'avant la pose\n" and not os.path.exists(os.path.join(mm.paquet, "maj", "encours")) and e_.get("etat") == "echec" and e_.get("code") == "interrompue"
      and any("interrompue" in l for l in r_[0]["Lignes"]))
ajoute("mise à jour : reprise par l'assistant (constat 7)", "« Revenir » (comme « Mettre à jour ») commence par rendre une pose interrompue depuis precedente\\ (le noyau à moitié posé revient à l'octet, le marqueur est retiré), dit la ligne de reprise et note l'état echec « interrompue »",
       f"noyau rendu {lire(noyau_p) == b'-- noyau d' + chr(39).encode() + b'avant la pose' + bytes([10])} ; état {e_.get('etat')}/{e_.get('code')} ; lignes {r_ and r_[0]['Lignes'][:2]}", ok)

# ---- constat 6 : « Installer ou mettre a jour » ne touche pas a precedente\ ; sans precedente, elle garde aussi les fichiers du paquet
cas = []
s_ = serveur()
mm = monde_maj()
mm.maj_libre = True
poser_precedente(mm, ancien=b"-- noyau du temps d'avant\n", rel_paquet="README.md")
prec0 = instantane(os.path.join(mm.paquet, "maj", "precedente"))
noyau_p = os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")
with open(noyau_p, "wb") as f:
    f.write(b"-- noyau abime\n")
s_o, _, _ = mm.jouer([{"op": "installer", "instance": "DCS.server", "adresse": s_.adresse, "jeton": JETON, "agent": True, "envoi": False, "toutes": False}])
r_ = s_o["sorties"][0]["r"] if s_o["ok"] else {"Ok": False}
cas.append(("la précédente existe : intacte", r_["Ok"] and instantane(os.path.join(mm.paquet, "maj", "precedente")) == prec0 and lire(noyau_p) == lire(os.path.join(mm.paquet, "readyroom_agent_noyau.lua"))
            and not os.path.exists(os.path.join(mm.paquet, "maj", "reprise")) and not os.path.exists(os.path.join(mm.paquet, "maj", "encours")), f"Ok {r_['Ok']} ; précédente modifiée {differences(prec0, instantane(os.path.join(mm.paquet, 'maj', 'precedente'))) or 'non'}"))
mm = monde_maj()
mm.maj_libre = True
with open(os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua"), "wb") as f:
    f.write(b"-- noyau abime\n")
paquet_avant = {k: v for k, v in instantane(mm.paquet).items() if not k.startswith("maj")}
s_o, _, _ = mm.jouer([{"op": "installer", "instance": "DCS.server", "adresse": s_.adresse, "jeton": JETON, "agent": True, "envoi": False, "toutes": False}])
r_ = s_o["sorties"][0]["r"] if s_o["ok"] else {"Ok": False}
fm_ = os.path.join(mm.paquet, "maj", "precedente", "manifeste.json")
man_ = json.load(open(fm_, encoding="utf-8")) if os.path.exists(fm_) else {"entrees": []}
n_p = [e for e in man_["entrees"] if e["zone"] == "paquet"]
cas.append(("sans précédente : elle en crée une avec les fichiers du paquet", r_["Ok"] and len(n_p) >= 5 and all(not e["ecrit"] for e in n_p)
            and paquet_avant == {k: v for k, v in instantane(mm.paquet).items() if not k.startswith("maj")}, f"Ok {r_['Ok']} ; entrées du paquet {len(n_p)}"))
s_.arreter()
ajoute("mise à jour : installer sans remplacer le paquet (constat 6)", "« Installer ou mettre à jour » ne touche pas à maj\\precedente\\ si elle existe (identique à l'octet, ni reprise ni marqueur ne restent) ; sinon il en crée une qui garde aussi les fichiers du paquet (copie seule, le paquet est intact)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ================================================================== ce qu'il touche (les contrôles de jeton sur tout le banc sont plus bas)
ajoute("ce qu'il touche", "toutes les passes du banc : aucun fichier créé, modifié ou supprimé hors du §3.11 ; aucune requête autre que la sonde (et, portes « diagnostic à distance », le rapport envoyé sur « Oui ») ; le jeton ne figure dans aucune sortie du banc",
       "", True)      # complétée après les dernières portes

# ================================================================== interdits
tout = {f: OCTETS[f].decode("utf-8-sig") for f in FICHIERS_ASSISTANT}
tout["ReadyRoom_Assistant.cmd"] = cmd_b.decode("ascii", "replace")
interdit_txt = re.compile(r"Invoke-Expression|\biex\b|Invoke-WebRequest|Invoke-RestMethod|Start-BitsTransfer|DownloadString|DownloadFile|DownloadData|WebClient|"
                          r"Set-ExecutionPolicy|New-ItemProperty|Set-ItemProperty|Remove-ItemProperty|\.(SetValue|CreateSubKey|DeleteValue|DeleteSubKey|DeleteSubKeyTree)\(|OpenSubKey\([^)]*\$true|OpenBaseKey|RegistryKeyPermissionCheck|\breg(\.exe)?\s+(add|delete|import)|"
                          r"New-NetFirewallRule|Set-NetFirewallRule|netsh|secedit|gpupdate|LGPO|Register-ScheduledTask|Unregister-ScheduledTask|Set-ScheduledTask|"
                          r"Add-Type\s+-(TypeDefinition|MemberDefinition)|Invoke-Command|Enable-PSRemoting|Get-Credential|ConvertTo-SecureString|Remove-Item|Set-Content|Out-File")
trouve = [f"{n} : {mm.group(0)}" for n, t_ in tout.items() for mm in interdit_txt.finditer(t_)]
# les commandes appelées : aucune autre que celles que l'assistant se donne le droit d'utiliser
OK_CMD = {"Set-StrictMode", "Join-Path", "Split-Path", "Add-Type", "New-Object", "ConvertFrom-Json", "ConvertTo-Json", "Where-Object", "Sort-Object", "ForEach-Object",
          "Write-Host", "Write-Output", "Start-Process", "Start-Sleep", "Get-Process", "Get-ItemProperty", "Get-CimInstance", "Get-ScheduledTask", "Get-ScheduledTaskInfo",
          "Start-ScheduledTask", "Get-UICulture", "Get-ExecutionPolicy", "Get-Content", "Get-Command", "Out-String", "Select-Object", "Resolve-Path"}
fonctions = set()
for f in FICHIERS_ASSISTANT:
    fonctions |= set(ASTS[f]["fonctions"])
MODULE_MAJ = os.path.join(RACINE, "envoi", "readyroom_maj.ps1")      # 1.3.0 : le module commun a l'envoi et a l'assistant ; ses propres interdits : banc/envoi/portes_maj.py
MODULE_DIAG = [os.path.join(RACINE, "envoi", f) for f in ("readyroom_diagnostic.ps1", "readyroom_ordres.ps1")]      # 1.10.0 : le rapport de l'agent et son envoi ; leurs propres interdits : banc/envoi/portes_envoi.py
MODULE_CALQUE = os.path.join(RACINE, "envoi", "readyroom_calque.ps1")      # 1.4.0 : la lecture et la conversion du calque, communes a l'envoi et a l'assistant ; ses propres interdits : banc/envoi/portes_envoi.py
fonctions |= set(ast(MODULE_MAJ)["fonctions"]) | set(ast(MODULE_CALQUE)["fonctions"]) | {f_ for m_ in MODULE_DIAG for f_ in ast(m_)["fonctions"]} | {"Get-ErreurInterne"}
hors = sorted({c for f in FICHIERS_ASSISTANT for c in ASTS[f]["commandes"] if c not in OK_CMD and c not in fonctions and c != "<dynamique>"})
dyn = sorted({f for f in FICHIERS_ASSISTANT if "<dynamique>" in ASTS[f]["commandes"]})
# 1.4.0 : l'assistant lit et convertit le calque (« Essayer la lecture »), il ne l'envoie jamais : ni Send-Calque, ni Invoke-Calque dans assistant/ (ses seules requetes reseau sont la sonde et, sur « Oui », le rapport de diagnostic)
envoie = [f"{n} : {mm.group(0)}" for n, t_ in tout.items() for mm in re.finditer(r"Send-Calque|Invoke-Calque\b", t_)]
ok_i = not trouve and not hors and not envoie
ajoute("interdits", "ni Invoke-Expression, ni téléchargement, ni Set-ExecutionPolicy, ni écriture au registre ou à la stratégie de groupe ; Register-ScheduledTask et Unregister-ScheduledTask absents d'assistant/ ; l'assistant ne contient ni Send-Calque, ni Invoke-Calque (il lit le calque, il ne l'envoie jamais)",
       f"motifs interdits : {trouve or 'aucun'} ; envoi du calque : {envoie or 'aucun'} ; commandes hors liste : {hors or 'aucune'} ; appels dynamiques (& $x) : {dyn or 'aucun'} ; Register/Unregister-ScheduledTask dans assistant/ : "
       f"{any(re.search(r'(Un)?[Rr]egister-ScheduledTask', t_) for t_ in tout.values())}", ok_i)

# ================================================================== presse-papiers (version 0.2.2)
motif_pp = re.compile(r"clipboard|clip\.exe|pressepapiers", re.I)
occ_pp = {f: len(motif_pp.findall(tout[f])) for f in FICHIERS_ASSISTANT}
ajoute("presse-papiers", "dans les trois .ps1 d'assistant/, aucune occurrence (sans tenir compte de la casse, commentaires compris) de clipboard, clip.exe ni PressePapiers",
       "occurrences : " + " ; ".join(f"{f} {n}" for f, n in occ_pp.items()), not any(occ_pp.values()))

# ================================================================== la ligne de crédit (D1 : en tête de la fenêtre et du diagnostic)
CREDIT = "Based on Squadron Ready Room Agent by MirabelleBenou and the 4th VEAW virtual wing — https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent"


def deuxieme_ligne(t_):
    ls = [l.rstrip("\r") for l in t_.lstrip("\ufeff").replace("\r\n", "\n").split("\n")]
    return ls[1] if len(ls) > 1 else ""


credit_textes = fr_.get("credit") == CREDIT and en_.get("credit") == CREDIT
credit_fenetre = "(T 'credit')" in tout["assistant.ps1"]
credit_diag = all(deuxieme_ligne(t_) == CREDIT for t_ in (out_fr, out_en, texte_fen, fichier_txt, texte_sonde))
ajoute("crédit", "la ligne d'attribution de la LICENSE (avec l'adresse du dépôt) : clé credit identique en fr et en ; affichée en tête de la fenêtre ; 2e ligne du diagnostic (-Diagnostic fr et en, geste, fichier écrit, avec sonde)",
       f"clé fr et en au mot près : {credit_textes} ; étiquette sous le titre de la fenêtre : {credit_fenetre} ; 2e ligne du diagnostic : {credit_diag}",
       credit_textes and credit_fenetre and credit_diag)

# ================================================================== intouchables
INTOUCHABLES = ["readyroom_agent.lua", "readyroom_agent_noyau.lua", "readyroom_agent_reglages.lua", "ReadyRoom_Assistant.cmd", "envoi/readyroom_envoi.ps1", "envoi/readyroom_maj.ps1", "envoi/readyroom_calque.ps1", "envoi/readyroom_ordres.ps1", "envoi/readyroom_etat.ps1", "envoi/readyroom_diagnostic.ps1", "envoi/readyroom_depot.ps1", "envoi/readyroom_arret.ps1", "maj.json", "envoi/installer_envoi.ps1", "envoi/readyroom_envoi.exemple.json", "FORMAT_RRLOG_v6.fr.md"]
sha_base = json.load(open(os.path.join(ici, "sha256_base.json"), encoding="utf-8")) if os.path.exists(os.path.join(ici, "sha256_base.json")) else {}
src = sorted(f for f in os.listdir(os.path.join(RACINE, "banc", "src")))
ecarts_i = []
mesures = {}
for f in INTOUCHABLES + ["banc/src/" + x for x in src]:
    h = sha256_fichier(os.path.join(RACINE, f))
    mesures[f] = h
    if sha_base.get(f) != h:
        ecarts_i.append(f)
ajoute("intouchables", "readyroom_agent.lua, ReadyRoom_Assistant.cmd, banc/src/*, envoi/*, FORMAT_RRLOG_v6.fr.md identiques à la base (sha256) ; la base est celle de la tête du lot (les fichiers changés à dessein : agent, sources, envoi, format v6) ; la 1.3.0 ne change dans l'envoi que le numéro de version ; elle se met à jour avec le commit qui les change",
       f"{len(mesures)} fichiers comparés ; écarts : {ecarts_i or 'aucun'}", not ecarts_i and len(sha_base) == len(mesures))

# ================================================================== le design de la fenêtre : portes sur les textes, la marque, la langue, le diagnostic
SRC_ASSISTANT = tout["assistant.ps1"]
ASSISTANT_PS1 = {f: tout[f] for f in FICHIERS_ASSISTANT}

# -- toute clé utilisée par la fenêtre existe en fr et en
cles = set(re.findall(r"\bT '([a-z_0-9]+)'", SRC_ASSISTANT))
cles |= set(re.findall(r"New-Bouton(?:Langue)? '([a-z_0-9]+)'", SRC_ASSISTANT))
cles |= set(re.findall(r"Set-CleTexte \$[A-Za-z_:.0-9]+ '([a-z_0-9]+)'", SRC_ASSISTANT))
cles |= set(re.findall(r"@\('(lien_[a-z]+)'", SRC_ASSISTANT))
cles |= {"pastille_" + c for c in ("vert", "orange", "rouge", "gris")}
NOUVELLES = ["bandeau_titre", "sous_titre", "langue_fr", "langue_en", "langue_aide", "pastille_vert", "pastille_orange", "pastille_rouge", "pastille_gris",
             "lien_github", "lien_courriel", "lien_discord", "ui_lien_erreur"]
manque_fr = sorted(k for k in cles if k not in fr_)
manque_en = sorted(k for k in cles if k not in en_)
nouv_ko = sorted(k for k in NOUVELLES if k not in cles or not fr_.get(k, "").strip() or not en_.get(k, "").strip())
MOTS = {"fr": ("EN ORDRE", "À VOIR", "À FAIRE", "INFO"), "en": ("OK", "CHECK", "TO DO", "INFO")}
mots_ok = tuple(fr_.get("pastille_" + c) for c in ("vert", "orange", "rouge", "gris")) == MOTS["fr"] and tuple(en_.get("pastille_" + c) for c in ("vert", "orange", "rouge", "gris")) == MOTS["en"]
liens_txt_ok = (fr_.get("lien_courriel") == "Écrire : mirabellebenou@ikmail.com" and en_.get("lien_courriel") == "Email: mirabellebenou@ikmail.com"
                and fr_.get("lien_github") == en_.get("lien_github") == "GitHub — dcs-squadron-ready-room-agent"
                and fr_.get("lien_discord") == en_.get("lien_discord") == "Discord — L'atelier DCS OS")
ajoute("design : clés de textes", "chaque clé utilisée par assistant.ps1 (T, boutons, Set-CleTexte, liens, pastilles) existe en fr et en ; les 13 clés nouvelles sont non vides des deux côtés ; les mots des pastilles et les libellés des liens au mot près",
       f"{len(cles)} clés utilisées ; absentes en fr : {manque_fr or 'aucune'} ; absentes en en : {manque_en or 'aucune'} ; nouvelles manquantes ou vides : {nouv_ko or 'aucune'} ; "
       f"mots des pastilles (EN ORDRE/À VOIR/À FAIRE/INFO ; OK/CHECK/TO DO/INFO) : {mots_ok} ; libellés des liens : {liens_txt_ok}",
       not manque_fr and not manque_en and not nouv_ko and mots_ok and liens_txt_ok and len(cles) > 30)

# -- les trois adresses exactes, vivant une seule fois dans textes.ps1
ADRESSES = {"github": "https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent", "courriel": "mailto:mirabellebenou@ikmail.com", "discord": "https://discord.gg/X4h39UFWSp"}
rc, out = pwsh_json(["-Command", ". '" + CHEMINS["textes.ps1"] + "'; ConvertTo-Json -InputObject (Get-AdressesLiens) -Depth 3"])
try:
    adr = json.loads(out)
except ValueError:
    adr = {}
N_LIENS = SRC_ASSISTANT.count("@('lien_")
UN_LINKLABEL = SRC_ASSISTANT.count("System.Windows.Forms.LinkLabel") == 1
ailleurs = sorted(f for f in ("assistant.ps1", "noyau.ps1") if re.search(r"discord\.gg|mailto:|ikmail|https?://github\.com/MirabelleBenou", ASSISTANT_PS1[f]))
ajoute("design : adresses des liens", "les trois adresses exactes (GitHub, mailto, Discord) dans Get-AdressesLiens de textes.ps1 et nulle part ailleurs dans le code ; la fenêtre les lit par Get-AdressesLiens et les ouvre par Start-Process",
       f"adresses lues : {adr} ; égales : {adr == ADRESSES} ; autres fichiers qui les écrivent : {ailleurs or 'aucun'} ; Get-AdressesLiens appelée par la fenêtre : {'Get-AdressesLiens' in SRC_ASSISTANT} ; "
       f"Start-Process dans Open-Lien : {'Start-Process -FilePath $Adresse' in SRC_ASSISTANT} ; trois LinkLabel (une boucle, trois clés) : {UN_LINKLABEL and N_LIENS == 3}",
       adr == ADRESSES and not ailleurs and "Get-AdressesLiens" in SRC_ASSISTANT and "Start-Process -FilePath $Adresse" in SRC_ASSISTANT and UN_LINKLABEL and N_LIENS == 3)

# -- rien d'encodé dans assistant/ : ni base64 long, ni Add-Type -TypeDefinition
b64 = {f: [x for x in re.findall(r"[A-Za-z0-9+/]{200,}={0,2}", t_)] for f, t_ in ASSISTANT_PS1.items()}
b64_n = {f: len(v) for f, v in b64.items()}
TYPES_ADD = sorted(set(re.findall(r"Add-Type\s+(-\w+)", SRC_ASSISTANT)))
addtype = {f: len(re.findall(r"Add-Type\s+-(TypeDefinition|MemberDefinition)|FromBase64String|\[Convert\]::ToBase64", t_, re.I)) for f, t_ in ASSISTANT_PS1.items()}
telech = {f: len(re.findall(r"Invoke-WebRequest|Invoke-RestMethod|DownloadFile|DownloadString|WebClient|Start-BitsTransfer|Get-Clipboard|Set-Clipboard|\bclip\b", t_, re.I)) for f, t_ in ASSISTANT_PS1.items()}
plus_long = max([len(x) for v in b64.values() for x in v] or [0])
ajoute("design : rien d'encodé", "dans les trois .ps1 d'assistant/ : aucune chaîne base64 de plus de 200 caractères, aucun Add-Type -TypeDefinition ni FromBase64String, aucun téléchargement, aucun presse-papiers",
       f"chaînes base64 ≥ 200 : {b64_n} (plus longue chaîne alphanumérique : {plus_long}) ; Add-Type de code / base64 : {addtype} ; téléchargement ou presse-papiers : {telech} ; "
       f"options d'Add-Type utilisées : {TYPES_ADD}",
       not any(b64_n.values()) and not any(addtype.values()) and not any(telech.values()) and set(TYPES_ADD) <= {"-AssemblyName"})

# -- la marque, à côté du script : présente, empreintes
MARQUE = os.path.join(RACINE, "assistant", "marque")
EMPREINTES = {"insigne-ready-room-agent-128.png": "5cc3e89bd02e648d022966e2fb76a7b009a080c759e7c623ebf43b634623fc70",     # SHA256SUMS de la Ready Room (png/)
              "OFL-Oswald.txt": "0687c51a3126ae6963389181135a2eaea02f2e88f31230d27409952f28e84da5",                        # licence de la police, identique à .github/marque/
              "oswald-600.ttf": "0c7e15ea13c92b790e546d2b5db09aeca7367ec468a7b0048f513fe461f29522"}                        # Oswald 600, TrueType
present = sorted(os.listdir(MARQUE)) if os.path.isdir(MARQUE) else []
mes_h = {f: (sha256_fichier(os.path.join(MARQUE, f)) if f in present else None) for f in EMPREINTES}
png = lire(os.path.join(MARQUE, "insigne-ready-room-agent-128.png")) if "insigne-ready-room-agent-128.png" in present else b""
png_ok = png[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(png[16:20], "big") == 128 and int.from_bytes(png[20:24], "big") == 128
ttf = lire(os.path.join(MARQUE, "oswald-600.ttf")) if "oswald-600.ttf" in present else b""
ttf_ok = ttf[:4] in (b"\x00\x01\x00\x00", b"true") and (b"Oswald" in ttf or b"\x00O\x00s\x00w\x00a\x00l\x00d" in ttf)
ofl_gh = sha256_fichier(os.path.join(RACINE, ".github", "marque", "OFL-Oswald.txt")) if os.path.exists(os.path.join(RACINE, ".github", "marque", "OFL-Oswald.txt")) else None
ga_txt = "\n".join(l.strip() for l in lire(os.path.join(RACINE, ".gitattributes"), "r").splitlines())
binaires = ("assistant/marque/*.png binary" in ga_txt) and ("assistant/marque/*.ttf binary" in ga_txt)
ajoute("design : marque", "assistant/marque/ contient l'insigne 128 px (empreinte de SHA256SUMS), oswald-600.ttf (TrueType) et OFL-Oswald.txt (même empreinte que .github/marque/) ; déclarés binaires dans .gitattributes ; le code les cherche à côté du script",
       f"présents : {present} ; empreintes : {mes_h} ; conformes : {all(mes_h[f] == h for f, h in EMPREINTES.items())} ; PNG 128 × 128 : {png_ok} ; TTF reconnu : {bool(ttf_ok)} ; "
       f"licence = celle de .github/marque : {mes_h['OFL-Oswald.txt'] == ofl_gh} ; .gitattributes binaire : {binaires} ; "
       f"chemins par marque\\ : {'marque' in SRC_ASSISTANT and 'oswald-600.ttf' in SRC_ASSISTANT and 'insigne-ready-room-agent-128.png' in SRC_ASSISTANT}",
       present == sorted(EMPREINTES) and all(mes_h[f] == h for f, h in EMPREINTES.items()) and png_ok and bool(ttf_ok) and mes_h["OFL-Oswald.txt"] == ofl_gh and binaires
       and "oswald-600.ttf" in SRC_ASSISTANT and "insigne-ready-room-agent-128.png" in SRC_ASSISTANT)

# -- la langue choisie : ReadyRoom_Assistant.json, fonctions isolées de noyau.ps1, éprouvées sous pwsh
mL = Monde()
dossier_l = os.path.join(mL.racine, "langue")
os.makedirs(dossier_l)
rc, out = pwsh_json(["-File", os.path.join(ici, "essai_langue.ps1"), os.path.join(mL.paquet, "assistant"), dossier_l])
try:
    L = json.loads(out)
except ValueError:
    L = {"erreur": out[:400]}
ill = L.get("illisible", {})
attendu_ill = {k: "" for k in ("accolade", "vide", "autre_langue", "liste", "nombre", "sans_cle", "nul", "texte_fou")}
win = L.get("windows")
langue_ok = (L.get("nom") == "ReadyRoom_Assistant.json" and L.get("absent") == "" and L.get("ecrit_en") is True and L.get("contenu_en") == '{"langue":"en"}' and L.get("octets_en") == 15
             and L.get("lu_en") == "en" and L.get("ecrit_fr") is True and L.get("contenu_fr") == '{"langue":"fr"}' and L.get("lu_fr") == "fr" and L.get("json_langue") == "fr"
             and ill == attendu_ill and L.get("ctx_fichier_en") == "en" and L.get("ctx_force_fr") == "fr" and L.get("ctx_fichier_fr") == "fr" and L.get("ctx_force_en") == "en"
             and win in ("fr", "en") and L.get("ctx_illisible") == win and L.get("ctx_absent") == win
             and L.get("ecrit_dossier_absent") is False and L.get("ecrit_invalide") is False and L.get("apres_invalide") == '{"langue":"fr"}'
             and L.get("paquet_vide_lu") == "" and L.get("paquet_vide_ecrit") is False)
noyau_modifie = tout["noyau.ps1"]
ajoute("design : langue choisie", "ReadyRoom_Assistant.json à la racine du paquet, {\"langue\":\"en\"} : lu, écrit, absent, illisible (accolade, vide, autre langue, liste, nombre, sans clé, nul, binaire) → chaîne vide sans exception ; -Langue prime, puis le fichier, puis Windows ; écriture impossible → faux sans exception ; noyau.ps1 ne charge jamais WinForms",
       (f"fichier {L.get('nom')} ; absent {L.get('absent')!r} ; écrit en {L.get('ecrit_en')} ({L.get('octets_en')} octets, {L.get('contenu_en')}) lu {L.get('lu_en')!r} ; écrit fr {L.get('ecrit_fr')} lu {L.get('lu_fr')!r} ; illisibles : {ill} ; "
        f"contexte : fichier en → {L.get('ctx_fichier_en')}, -Langue fr sur fichier en → {L.get('ctx_force_fr')}, fichier fr → {L.get('ctx_fichier_fr')}, -Langue en sur fichier fr → {L.get('ctx_force_en')}, "
        f"illisible → {L.get('ctx_illisible')}, absent → {L.get('ctx_absent')} (Windows : {win}) ; dossier absent → {L.get('ecrit_dossier_absent')} ; langue invalide → {L.get('ecrit_invalide')}, fichier inchangé {L.get('apres_invalide')} ; "
        f"paquet vide : lu {L.get('paquet_vide_lu')!r}, écrit {L.get('paquet_vide_ecrit')}" + (f" ; ERREUR {L['erreur']}" if "erreur" in L else "")),
       langue_ok and "Windows.Forms" not in noyau_modifie and "System.Drawing" not in noyau_modifie)

# -- la fenêtre : ce qu'on peut vérifier sans Windows (le rendu, lui, est vu par Benoit)
F = ASTS["assistant.ps1"]["textes"]
couleurs = ["1D2B4E", "26385F", "C9A64A", "9C7E2F", "F4F1EA", "FBFAF6", "D9D2C1", "1E2433", "6B6F78", "B23A3A", "C98A2B", "3E8E5A", "8A8F99"]
coul_absentes = [c for c in couleurs if c.lower() not in SRC_ASSISTANT.lower()]
fonct = lambda n: F.get(n, "")
ctrl = {
    "police : PrivateFontCollection, repli Segoe UI Semibold, try/catch": "PrivateFontCollection" in fonct("Initialize-PoliceMarque") and "Segoe UI Semibold" in fonct("Initialize-PoliceMarque") and "catch" in fonct("Initialize-PoliceMarque"),
    "insigne : absent ou illisible → $null, try/catch": "return $null" in fonct("New-ImageInsigne") and "catch" in fonct("New-ImageInsigne"),
    "pastilles dessinées (GraphicsPath, AddArc, lissage)": all(x in fonct("Invoke-DessinPastille") for x in ("GraphicsPath", "AddArc", "SmoothingMode")),
    "liens : Start-Process, erreur dans le résultat": "Start-Process" in fonct("Open-Lien") and "Show-Lignes" in fonct("Open-Lien") and "catch" in fonct("Open-Lien"),
    "sélecteur : Set-LangueFenetre écrit le choix, relit les textes, relance les états": all(x in fonct("Set-LangueFenetre") for x in ("Save-LangueChoisie", "Update-Textes", "Update-Fenetre", "Get-TablesTextes")),
    "Update-Textes relit toutes les clés liées": "Get-TexteLie" in fonct("Update-Textes") and "Set-PositionLiens" in fonct("Update-Textes"),
    "deux boutons de langue FR et EN": SRC_ASSISTANT.count("New-BoutonLangue 'langue_") == 2,
    "la relance élevée passe la langue courante": "-Langue ' + $ctx.Langue" in SRC_ASSISTANT,
    "mise à l'échelle : AutoScaleMode Dpi": "AutoScaleMode]::Dpi" in SRC_ASSISTANT,
    "aucune zone codée pour un seul texte (Set-CleTexte sur les étiquettes)": SRC_ASSISTANT.count("Set-CleTexte") >= 12,
}
ajoute("design : fenêtre", "les 13 couleurs de la charte dans le code ; police Oswald avec repli sans message ; insigne facultatif ; pastilles dessinées ; trois liens par Start-Process ; sélecteur qui relit les textes et les états ; langue passée à la relance élevée ; AutoScaleMode Dpi",
       f"couleurs absentes : {coul_absentes or 'aucune'} ; " + " ; ".join(f"{k} : {v}" for k, v in ctrl.items()),
       not coul_absentes and all(ctrl.values()))

# -- boutons dessinés par nous, largeurs calculées, crédit entier (addendum 1)
rc, out = pwsh_json(["-File", os.path.join(ici, "analyse_boutons.ps1"), CHEMINS["assistant.ps1"]])
try:
    AB = json.loads(out)
except ValueError:
    AB = {"appels": [], "parametres": [], "erreur": out[:300]}
appels_b = AB.get("appels", [])
largeur_const = [a for a in appels_b if a.get("entiers", 0) or a.get("arguments") != 2]
FB = ASTS["assistant.ps1"]["textes"]
fb = lambda n: FB.get(n, "")
COULEURS_B = ["5A6683", "E6E1D3", "B8BCC6", "8A8F99", "1D2B4E", "C9A64A"]
cb_absentes = [c for c in COULEURS_B if c.lower() not in SRC_ASSISTANT.lower()]
ctrl_b = {
    "six appels de New-Bouton, deux arguments (clé, gras), aucun entier": len(appels_b) == 6 and not largeur_const and AB.get("parametres") == ["Cle", "Gras"],
    "le texte est dessiné par TextRenderer.DrawText, centré, sans ellipse": all(x in fb("Invoke-DessinBouton") for x in ("TextRenderer]::DrawText", "HorizontalCenter", "VerticalCenter", "SingleLine")) and "EndEllipsis" not in fb("Invoke-DessinBouton"),
    "dessin sur l'état Enabled, survol et focus (liseré or)": all(x in fb("Invoke-DessinBouton") for x in ("$Ctl.Enabled", "Survol", "$Ctl.Focused", "$c.Or")),
    "chaque bouton d'action a son Paint, MouseEnter, MouseLeave, GotFocus, LostFocus": all(x in fb("New-Bouton") for x in ("Add_Paint", "Add_MouseEnter", "Add_MouseLeave", "Add_GotFocus", "Add_LostFocus")),
    "largeur mesurée : MeasureText + 24, minimum 74, écart 6, repli d'un demi-point": "MeasureText" in fb("Get-LargeursBoutons") and "+ 24" in fb("Get-LargeursBoutons") and "74" in fb("Get-LargeursBoutons")
        and "$ecart = 6" in fb("Set-PositionBoutons") and "- 0.5" in fb("Set-PositionBoutons"),
    "la rangée est recalculée à chaque changement de langue (Update-Textes)": "Set-PositionBoutons" in fb("Update-Textes") and "Update-Credit" in fb("Update-Textes"),
    "crédit : mesuré, deux lignes avant « — https:// », le pied grandit, aucune ellipse": "MeasureText" in fb("Update-Credit") and "`n— https://" in fb("Update-Credit") and "$script:Pied.Height" in fb("Update-Credit") and "ClientSize" in fb("Update-Credit")
        and "$credit.AutoEllipsis = $false" in SRC_ASSISTANT,
}
ajoute("design : boutons et crédit", "texte de chaque bouton d'action dessiné par nous (actif ou non) ; la largeur d'un bouton n'est plus une constante (arbre syntaxique : New-Bouton ne reçoit que la clé et le gras) ; crédit mesuré, sur deux lignes si besoin, jamais d'ellipse",
       f"appels de New-Bouton : {[(a.get('arguments'), a.get('entiers')) for a in appels_b]} ; paramètres {AB.get('parametres')} ; couleurs absentes : {cb_absentes or 'aucune'} ; " + " ; ".join(f"{k} : {v}" for k, v in ctrl_b.items()),
       all(ctrl_b.values()) and not cb_absentes)

# ================================================================== version 1.3.1 : les réglages en place, visibles (V1 à V6)
BUL = "•" * 8
FIN_FR = " — laissez le champ vide pour le garder"
FIN_EN = " — leave the field empty to keep it"


def ligne_attendue(langue, masque, court=False):
    if langue == "fr":
        return "Jeton en place : " + masque + ("" if court else FIN_FR)
    return "Token in place: " + masque + ("" if court else FIN_EN)


def masque_attendu(v):
    if not isinstance(v, str):
        return BUL
    j = v.strip()
    return BUL + (j[-4:] if len(j) >= 12 else "")


# ---- V2 : le masque, une seule fonction
JT_40 = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0"
valeurs = ["", "a", "abcdefgh", "abcdefghijk", "abcdefghijkl", JT_40, "  abcdefghijkl  ", "abcd efghijkl", None, 42, True]
mm = monde_maj()
s_, d_ = mm.op([{"op": "masque", "valeurs": valeurs}])
r_ = s_["sorties"][0]["r"] if s_["ok"] else []
if isinstance(r_, str):
    r_ = [r_]
att = [masque_attendu(v) for v in valeurs]
ok_val = s_["ok"] and list(r_) == att
long_12, long_40 = (r_[4], r_[5]) if len(r_) > 5 else ("", "")
ok_forme = (len(long_12) == len(long_40) == 12 and all(len(x) in (8, 12) for x in r_)
            and JT_40[:4] not in long_40 and "abcd" not in long_12 and r_[3] == BUL and r_[0] == BUL and r_[1] == BUL)
sources_ps1 = {f: tout[f] for f in FICHIERS_ASSISTANT}
def hors_commentaires(t_):
    """le texte d'un .ps1 sans ses commentaires (ligne entière ou fin de ligne après un « # » hors guillemets : approchant, mais sans chaîne contenant « # » dans ces trois fichiers pour 0x2022 ni la puce)"""
    return "\n".join(re.sub(r"(?<![\"'$])\s#.*$", "", l) if not l.lstrip().startswith("#") else "" for l in t_.split("\n"))
puces = {f: len(re.findall(r"0x2022", hors_commentaires(t_))) + sum(1 for l in hors_commentaires(t_).split("\n") if chr(0x2022) in l) for f, t_ in sources_ps1.items()}
appels_masque = {f: len(re.findall(r"Get-JetonMasque\b", t_)) for f, t_ in sources_ps1.items()}
# la définition (la seule qui pose la puce) et ses emplois : Get-LigneAideJeton, Get-LignesReglagesEnPlace, Get-EtatEnvoi
noyau_f = ASTS["noyau.ps1"]["textes"]
def_masque = noyau_f.get("Get-JetonMasque", "")
une_seule = (puces == {"assistant.ps1": 0, "noyau.ps1": 1, "textes.ps1": 0} and "PadLeft(8, [char]0x2022)" in def_masque
             and all("Get-JetonMasque" in noyau_f.get(n, "") for n in ("Get-LigneAideJeton", "Get-LignesReglagesEnPlace", "Get-EtatEnvoi"))
             and appels_masque["assistant.ps1"] == 0)
ajoute("réglages visibles : le masque (V2)", "huit puces, puis les 4 derniers caractères du jeton seulement s'il en compte 12 ou plus, sinon huit puces seules ; jetons de 0, 1, 8, 11, 12 et 40 caractères (et rognés, avec une espace, nul, nombre, booléen) ; jamais plus de 4 caractères visibles, jamais la longueur (12 et 40 caractères : même masque de 12), jamais le début ; une seule fonction (Get-JetonMasque) pose les puces, et la ligne d'aide, la petite fenêtre et l'infobulle de l'envoi s'en servent",
       f"masques {[(len(v) if isinstance(v, str) else v, m_[8:]) for v, m_ in zip(valeurs, r_)]} ; conformes {ok_val} ; formes {ok_forme} ; puces par fichier {puces} ; emplois {appels_masque}, une seule fonction {une_seule}" + ("" if s_["ok"] else " ; ERREUR " + s_.get("erreur", "")),
       ok_val and ok_forme and une_seule)

# ---- V1 : la ligne d'aide sous le champ
cas = []
for lg in ("fr", "en"):
    mm = monde_maj(lg)
    s_, d_ = mm.op([{"op": "ligne_jeton", "jeton": JETON}, {"op": "ligne_jeton", "jeton": JETON, "court": True}, {"op": "ligne_jeton", "jeton": JETON, "clair": True}])
    r_ = [x["r"] for x in s_["sorties"]] if s_["ok"] else [{}, {}, {}]
    masque = BUL + JETON[-4:]
    cas.append((f"{lg} : jeton en place masqué", r_[0].get("texte") == ligne_attendue(lg, masque) and r_[0].get("clair") is False, r_[0].get("texte")))
    cas.append((f"{lg} : forme courte", r_[1].get("texte") == ligne_attendue(lg, masque, court=True) and r_[1].get("clair") is False, r_[1].get("texte")))
    cas.append((f"{lg} : en clair (bouton Afficher)", r_[2].get("clair") is True and r_[2].get("texte") == ligne_attendue(lg, "<JETON>"), r_[2].get("texte")))
    # jeton court : huit puces seules ; pas de jeton : l'aide d'avant ; configuration illisible ou absente : l'aide d'avant
    mm = monde_maj(lg, jeton="court-8c")
    s_, _ = mm.op([{"op": "ligne_jeton", "jeton": "court-8c"}])
    cas.append((f"{lg} : jeton de 9 caractères", s_["ok"] and s_["sorties"][0]["r"]["texte"] == ligne_attendue(lg, BUL), s_["sorties"][0]["r"]["texte"] if s_["ok"] else s_.get("erreur")))
    aide = (fr_ if lg == "fr" else en_)["jeton_aide"]
    mm = monde_maj(lg)
    os.remove(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json"))
    s_, _ = mm.op([{"op": "ligne_jeton"}])
    cas.append((f"{lg} : configuration absente", s_["ok"] and s_["sorties"][0]["r"]["texte"] == aide, s_["sorties"][0]["r"]["texte"] if s_["ok"] else s_.get("erreur")))
    for nom, contenu in (("illisible (accolade)", b"{"), ("vide", b""), ("liste", b"[1,2]"), ("sans jeton", json.dumps({"adresse": "http://127.0.0.1:9" + ROUTE}).encode()),
                         ("jeton vide", json.dumps({"adresse": "http://127.0.0.1:9" + ROUTE, "jeton": "  "}).encode()), ("jeton nombre", json.dumps({"jeton": 123456789012345}).encode())):
        mm = monde_maj(lg)
        ecrire(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json"), contenu)
        s_, _ = mm.op([{"op": "ligne_jeton"}])
        cas.append((f"{lg} : configuration {nom}", s_["ok"] and s_["sorties"][0]["r"]["texte"] == aide, s_["sorties"][0]["r"]["texte"] if s_["ok"] else s_.get("erreur")))
# la configuration que la tâche désigne (un autre dossier), et le repli sur celle du paquet quand elle ne se lit pas
mm = monde_maj("fr")
ancien = mm.ancien_dossier(avec_config="http://127.0.0.1:9" + ROUTE, jeton="JETON-B-ANCIEN-9")
mm.tache(script=os.path.join(ancien, "readyroom_envoi.ps1"))
s_, _ = mm.op([{"op": "ligne_jeton", "jeton": "JETON-B-ANCIEN-9"}, {"op": "ligne_jeton", "jeton": JETON}])
cas.append(("tâche vers un autre dossier : son jeton, pas celui du paquet",
            s_["ok"] and s_["sorties"][0]["r"]["texte"] == ligne_attendue("fr", BUL + "EN-9") and s_["sorties"][1]["r"]["texte"] == ligne_attendue("fr", BUL + "EN-9"), s_["sorties"][0]["r"]["texte"] if s_["ok"] else s_.get("erreur")))
mm = monde_maj("fr")
ancien = mm.ancien_dossier(avec_config=None)
mm.tache(script=os.path.join(ancien, "readyroom_envoi.ps1"))
s_, _ = mm.op([{"op": "ligne_jeton", "jeton": JETON}])
cas.append(("tâche vers un autre dossier sans configuration : celle du paquet (comme l'installation)", s_["ok"] and s_["sorties"][0]["r"]["texte"] == ligne_attendue("fr", BUL + JETON[-4:]), s_["sorties"][0]["r"]["texte"] if s_["ok"] else s_.get("erreur")))
# addendum 1 (A4) : un dossier de configuration absent (refus de la validation complete) ne prive pas la ligne d'aide de son jeton : lecture brute seule
mm = monde_maj("fr")
cfg_dossier_absent = json.dumps({"adresse": "http://127.0.0.1:9" + ROUTE, "jeton": JETON, "dossier": "/dossier/qui/n/existe/pas"}).encode()
ecrire(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json"), cfg_dossier_absent)
s_, _ = mm.op([{"op": "ligne_jeton", "jeton": JETON}])
cas.append(("configuration dont le dossier n'existe pas : la ligne dit quand même le jeton en place (lecture brute, sans la validation)",
            s_["ok"] and s_["sorties"][0]["r"]["texte"] == ligne_attendue("fr", BUL + JETON[-4:]), s_["sorties"][0]["r"]["texte"] if s_["ok"] else s_.get("erreur")))
# la ligne trop large (un jeton de 200 caractères) perd sa fin, pas le jeton
jt_long = "Z" * 190 + "q7Kp"
mm = monde_maj("fr", jeton=jt_long)
s_, _ = mm.op([{"op": "fenetre", "jeton": jt_long, "etapes": [{"a": "ouvrir"}, {"a": "bascule"}]}])
o_ = s_["sorties"][0]["r"]["observations"] if s_["ok"] else [{}, {}]
cas.append(("ligne trop large (jeton de 194 caractères) : masquée entière, en clair la forme courte avec le jeton entier",
            s_["ok"] and o_[0]["aide"] == ligne_attendue("fr", BUL + "q7Kp") and o_[1]["aide"] == "Jeton en place : <JETON>" and o_[1]["aide_clair"] is True, f"{o_[0].get('aide')!r} / {o_[1].get('aide')!r}" if s_["ok"] else s_.get("erreur")))
ajoute("réglages visibles : le jeton en place sous le champ (V1)", "avec une configuration en place (celle que la tâche désigne, sinon celle du paquet comme l'installation) qui porte un jeton : « Jeton en place : ••••••••xxxx — laissez le champ vide pour le garder » (EN de même), la forme courte quand la ligne est trop large, le jeton entier à l'afficher ; sans jeton (absent, vide, nombre), sans configuration ou illisible (accolade, vide, liste) : l'aide d'avant ; la ligne suit la langue",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- V3 : l'œil (bascule, remasque), et le jeton entier nulle part ailleurs
jt = JETON
mm = monde_maj("fr", maj_mode="automatique", maj_pilotage=False)
etapes = [{"a": "ouvrir"}, {"a": "bascule"}, {"a": "bascule"}, {"a": "bascule"}, {"a": "actualiser"}, {"a": "bascule"}, {"a": "langue", "langue": "en"}, {"a": "bascule"},
          {"a": "bascule_en_geste"}, {"a": "pilotage", "coche": True}, {"a": "bascule"}, {"a": "liste_choisie", "index": 0}, {"a": "bascule"}, {"a": "infobulles", "instance": "DCS.server"},
          {"a": "actualiser"}, {"a": "infobulles", "instance": "DCS.server"},
          {"a": "bascule"}, {"a": "actualiser_leve"}]       # addendum 1 (A3) : le clic, puis une actualisation dont la première lecture lève
s_, d_, brut_ = mm.jouer([{"op": "fenetre", "jeton": jt, "etapes": etapes}, {"op": "etats", "instance": "DCS.server"}])
fen = s_["sorties"][0]["r"] if s_["ok"] else {"observations": [{}] * 18, "infobulles_total": 0}
nb_etats = len(s_["sorties"][1]["r"]) if s_["ok"] and isinstance(s_["sorties"][1]["r"], list) else -1
o = fen["observations"]
masque_fr, masque_en = BUL + jt[-4:], BUL + jt[-4:]
saisie = "saisie-du-banc"
def est_masque(x, lg):
    return (x.get("affiche") is False and x.get("champ_masque") is True and x.get("aide_clair") is False and x.get("bouton") == ("Afficher" if lg == "fr" else "Show")
            and x.get("aide") == ligne_attendue(lg, masque_fr) and x.get("champ_texte") == saisie and x.get("champ_raccourcis") is True)
def est_clair(x, lg):
    return (x.get("affiche") is True and x.get("champ_masque") is False and x.get("aide_clair") is True and x.get("bouton") == ("Masquer" if lg == "fr" else "Hide")
            and x.get("aide") == ligne_attendue(lg, "<JETON>") and x.get("champ_texte") == saisie and x.get("champ_raccourcis") is False)
suite = [
    ("ouverture : masqué", est_masque(o[0], "fr")), ("1er clic : jeton et champ en clair", est_clair(o[1], "fr")), ("2e clic : remasqué", est_masque(o[2], "fr")),
    ("clic puis actualisation : remasqué", est_clair(o[3], "fr") and est_masque(o[4], "fr")),
    ("clic puis changement de langue : remasqué, ligne en anglais", est_clair(o[5], "fr") and est_masque(o[6], "en")),
    ("en anglais, clic : en clair", est_clair(o[7], "en")), ("clic pendant un geste : sans effet", est_clair(o[8], "en")),
    ("un choix enregistré (case) relit la configuration : remasqué", est_masque(o[9], "en")),
    ("clic puis un autre choix enregistré : remasqué", est_clair(o[10], "en") and est_masque(o[11], "en")),
    # addendum 1 (A6) : le plancher vient du nombre d'états joués (deux séries d'infobulles : une par état plus la ligne « Envoi » du pied), pas d'un 14 écrit
    ("jamais dans une infobulle", all(x.get("infobulles_clair") is False for x in o) and nb_etats > 0 and fen.get("infobulles_total", 0) == 2 * (nb_etats + 1)),
    ("addendum 1 (A2) : en clair, le champ n'a ni Ctrl+C ni menu contextuel (ShortcutsEnabled faux) ; remasqué, ils reviennent", all(x.get("champ_raccourcis") is (not x.get("affiche")) for x in o)),
    ("addendum 1 (A3) : une actualisation dont la première lecture lève laisse le jeton masqué (champ, bouton, ligne neutre, raccourcis)",
     est_clair(o[16], "en") and o[17].get("a_leve") is True and o[17].get("affiche") is False and o[17].get("champ_masque") is True and o[17].get("champ_raccourcis") is True
     and o[17].get("aide_clair") is False and o[17].get("bouton") == "Show" and o[17].get("aide") == en_["jeton_aide"]),
    ("addendum 1 (A4) : à l'ouverture la ligne d'aide ne rejoue pas la validation complète ; les clics de « Afficher » ne relisent ni la tâche planifiée ni la validation",
     o[0].get("nb_validation") == 0 and o[0].get("nb_tache", 0) >= 1 and all(o[i].get("nb_validation") == 0 and o[i].get("nb_tache") == o[0].get("nb_tache") for i in (1, 2, 3))
     and o[4].get("nb_tache", 0) > o[3].get("nb_tache", 0)),      # témoin : l'actualisation, elle, relit bien la tâche (le compteur compte)
    ("jamais dans le résultat", all(x.get("resultat_clair") is False for x in o)),
]
# après la séance : le jeton entier n'est que dans la configuration (qui le porte déjà), nulle part ailleurs du monde
ou_trouve = []
for dp, dn, fn in os.walk(mm.racine):
    if os.path.relpath(dp, mm.racine).split(os.sep)[0] == "ctrl":
        continue
    for n in fn:
        p_ = os.path.join(dp, n)
        if n == "readyroom_envoi.json":
            continue
        if jt.encode() in lire(p_):
            ou_trouve.append(rel(p_, mm.racine))
pref = os.path.join(mm.paquet, "ReadyRoom_Assistant.json")
pref_ok = os.path.exists(pref) and json.loads(lire(pref, "r")) == {"langue": "en"}
suite.append(("après la séance : le jeton n'est dans aucun journal, fichier de préférences ni diagnostic du monde", not ou_trouve and pref_ok))
suite.append(("le brut de la séance ne dit pas le jeton", jt not in brut_ and jt not in json.dumps(s_)))
TEXTE_VU.append(brut_)
# le code : aucune infobulle, aucun Show-Lignes, aucun fichier n'est alimenté par le jeton ; l'état « affiché » n'est écrit nulle part
src_a = tout["assistant.ps1"]
lignes_code = src_a.split("\n")
sources_jeton = re.compile(r"Get-LigneAideJeton|Get-JetonDeBrute|Get-LignesReglagesEnPlace|ChampJeton\.Text|AideJeton\.Text|DlgZone\.Text|JetonAffiche|DlgClair")
puits = re.compile(r"SetToolTip|Show-Lignes|Out-File|Add-Content|Set-Content|WriteAllText|WriteAllBytes|Write-FichierUtf8|Save-LangueChoisie|Save-Diagnostic|Write-Host|Write-Output|Write-Error|Write-Verbose|MessageBox")
fuite_code = [f"{i + 1}: {l.strip()[:90]}" for i, l in enumerate(lignes_code) if puits.search(l) and sources_jeton.search(l) and not l.lstrip().startswith("#")]
etat_ecrit = [n for n, t_ in F.items() if n != "Show-Fenetre" and "$script:JetonAffiche" in t_ and re.search(r"Save-|Write-|WriteAll|Out-File|Set-Content|Add-Content", t_)]
suite.append(("code : le jeton et l'état « affiché » n'alimentent ni infobulle, ni Show-Lignes, ni fichier, ni boîte de message", not fuite_code and not etat_ecrit))
# l'actualisation, le changement de langue et la petite fenêtre remasquent dans le code lui-même (la fenêtre n'est pas jouée ici)
suite.append(("Update-Fenetre appelle Update-ReglagesLus, qui remasque (Set-JetonAffiche $false)", "Update-ReglagesLus" in F.get("Update-Fenetre", "") and "Set-JetonAffiche $false" in F.get("Update-ReglagesLus", "")))
suite.append(("Set-LangueFenetre remasque avant de relire les textes", re.search(r"Set-JetonAffiche \$false\s+Update-Textes", F.get("Set-LangueFenetre", "")) is not None))
suite.append(("Set-EtatJetonAffiche (sans lecture) : état, champ, raccourcis, bouton ; Set-JetonAffiche y ajoute la ligne d'aide relue",
              all(x in F.get("Set-EtatJetonAffiche", "") for x in ("UseSystemPasswordChar = (-not $Affiche)", "ShortcutsEnabled = (-not $Affiche)", "Update-BoutonOeil"))
              and not re.search(r"Get-|Read-|Update-AideJeton|ReadAll", F.get("Set-EtatJetonAffiche", "").replace("Update-BoutonOeil", ""))
              and "Set-EtatJetonAffiche $Affiche" in F.get("Set-JetonAffiche", "") and "Update-AideJeton" in F.get("Set-JetonAffiche", "")))
suite.append(("addendum 1 (A3) : Update-Fenetre remasque (Set-EtatJetonAffiche $false) AVANT toute lecture, c'est sa première instruction",
              re.search(r"\{\s*(#[^\n]*\s*)*Set-EtatJetonAffiche \$false\s", F.get("Update-Fenetre", "")) is not None and F.get("Update-Fenetre", "").find("Set-EtatJetonAffiche $false") < F.get("Update-Fenetre", "").find("Get-Situation")))
suite.append(("addendum 1 (A2) : la zone en lecture seule de « Réglages en place » n'a ni Ctrl+C ni menu contextuel", "$zone.ShortcutsEnabled = $false" in F.get("Show-DialogueReglages", "")))
suite.append(("addendum 1 (A4) : la ligne d'aide et « Afficher » lisent la configuration brute (-SansMotif) ; la petite fenêtre garde la validation complète",
              "-SansMotif $true" in F.get("Update-AideJeton", "") and "-SansMotif" in ASTS["noyau.ps1"]["textes"].get("Get-LigneAideJeton", "") and "SansMotif" not in ASTS["noyau.ps1"]["textes"].get("Get-LignesReglagesEnPlace", "")
              and "Get-ReglagesEnPlace -Ctx $Ctx" in ASTS["noyau.ps1"]["textes"].get("Get-LignesReglagesEnPlace", "")))
suite.append(("le bouton appelle Switch-JetonAffiche ; le champ du jeton est masqué à la création", "BtnOeil.Add_Click({ Switch-JetonAffiche })" in src_a and "ChampJeton.UseSystemPasswordChar = $true" in src_a))
suite.append(("l'aide du jeton n'est pas un mnémonique (un « & » du jeton s'afficherait mal)", "AideJeton.UseMnemonic = $false" in src_a))
ajoute("réglages visibles : le bouton Afficher (V3)", "un bouton à droite du champ bascule l'affichage en clair du jeton en place (ligne d'aide) et du texte saisi (UseSystemPasswordChar faux) ; le second clic remasque les deux ; l'actualisation qui relit la configuration, le changement de langue et un choix enregistré remasquent d'eux-mêmes ; l'état « affiché » ne s'écrit nulle part ; le jeton entier n'est ni dans une infobulle, ni dans le résultat (Show-Lignes), ni dans un journal, ReadyRoom_Assistant.json ou un diagnostic (le code ne l'y envoie jamais) ; aucun clic pendant un geste",
       f"{sum(1 for c in suite if c[1])}/{len(suite)} cas ; écarts : {[c[0] for c in suite if not c[1]] or 'aucun'} ; fichiers où le jeton a été trouvé : {ou_trouve or 'aucun'} ; lignes de code en cause : {fuite_code or 'aucune'}" + ("" if s_["ok"] else " ; ERREUR " + s_.get("erreur", "")),
       all(c[1] for c in suite) and s_["ok"])


# ---- V4 : « Réglages en place » : les lignes, les faits de l'infobulle
def lire_lignes(mm, lg, clair=False, jeton=None):
    s_, d_ = mm.op([{"op": "reglages_lignes", "clair": clair, "jeton": jeton or JETON}])
    if not s_["ok"]:
        return None, s_.get("erreur")
    r = s_["sorties"][0]["r"]
    return r, None


def cles_lignes(lignes_):
    d = {}
    for l in lignes_:
        if " : " in l and not l.startswith("Fichier") and not l.startswith("File") and l[:1] != " ":
            k, v = l.split(" : ", 1)
            d[k.strip()] = v
    return d


def dfl_bg(T_):
    """les quatre cles du calque (1.4.0) d'une configuration qui ne les porte pas : chacune dit sa valeur par defaut"""
    d = lambda x: T_["reg_defaut"].replace("{0}", x)
    return {"bg_actif": d("false"), "bg_dossier": d(T_["reg_aucun"]), "bg_coalition": d(T_["bg_def_coalition"]), "bg_psql": d(T_["bg_def_psql"])}


cas = []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    dfl = lambda x: T_["reg_defaut"].replace("{0}", x)
    # une configuration de la 1.3.x, toutes les clés
    mm = monde_maj(lg, saved_games=None, purge_jours=45, stable_min=10, borne_extinction_s=60, maj_mode="automatique", maj_pilotage=True)
    cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    cfg_j = json.load(open(cfg_p, encoding="utf-8"))
    cfg_j["saved_games"] = mm.sg
    open(cfg_p, "w", encoding="utf-8").write(json.dumps(cfg_j))
    r_, err = lire_lignes(mm, lg)
    d = cles_lignes(r_["lignes"]) if r_ else {}
    attendu = {"adresse": cfg_j["adresse"], "jeton": BUL + JETON[-4:], "dossier": cfg_j["dossier"], "saved_games": mm.sg, "purge_jours": "45", "stable_min": "10",
               "borne_extinction_s": "60", "maj_mode": "automatique", "maj_pilotage": "true", "ordres": dfl("true"), "etat": dfl("true"), "pilotage_serveur": dfl("false"), "arret_machine": dfl("false"), **dfl_bg(T_)}
    cas.append((f"{lg} : toutes les clés, le jeton masqué", r_ is not None and d == attendu and r_["lignes"][0] == T_["reg_fichier"].replace("{0}", cfg_p) and r_["clair"] is False, f"{d} ; première ligne {r_ and r_['lignes'][0]!r} ; {err or ''}"))
    r_, err = lire_lignes(mm, lg, clair=True)
    d = cles_lignes(r_["lignes"]) if r_ else {}
    cas.append((f"{lg} : le même, jeton en clair (bouton Afficher)", r_ is not None and r_["clair"] is True and d.get("jeton") == "<JETON>" and {k: v for k, v in d.items() if k != "jeton"} == {k: v for k, v in attendu.items() if k != "jeton"}, f"{d.get('jeton')}"))
    # une configuration de la 1.2.0 : pas de maj_*, pas de saved_games, pas de nombres
    mm = monde_maj(lg)
    cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    cfg_j = {"adresse": "http://127.0.0.1:9" + ROUTE, "jeton": JETON, "dossier": os.path.join(mm.inst_chemin(), "Logs", "ReadyRoom")}
    open(cfg_p, "w", encoding="utf-8").write(json.dumps(cfg_j))
    r_, err = lire_lignes(mm, lg)
    d = cles_lignes(r_["lignes"]) if r_ else {}
    attendu = {"adresse": cfg_j["adresse"], "jeton": BUL + JETON[-4:], "dossier": cfg_j["dossier"], "saved_games": dfl(mm.sg), "purge_jours": dfl("30"), "stable_min": dfl("15"),
               "borne_extinction_s": dfl("90"), "maj_mode": dfl("prevenir"), "maj_pilotage": dfl("false"), "ordres": dfl("true"), "etat": dfl("true"), "pilotage_serveur": dfl("false"), "arret_machine": dfl("false"), **dfl_bg(T_)}
    cas.append((f"{lg} : configuration de la 1.2.0 (sans maj_*, sans saved_games) : les défauts", r_ is not None and d == attendu, f"{d}"))
    # maj_mode hors forme, maj_pilotage hors forme : dit, avec le défaut qui s'applique
    mm = monde_maj(lg, maj_mode="toujours", maj_pilotage="oui")
    r_, err = lire_lignes(mm, lg)
    d = cles_lignes(r_["lignes"]) if r_ else {}
    cas.append((f"{lg} : valeurs hors forme", r_ is not None and d.get("maj_mode") == T_["reg_hors_forme"].replace("{0}", "toujours").replace("{1}", "prevenir")
                and d.get("maj_pilotage") == T_["reg_hors_forme"].replace("{0}", "oui").replace("{1}", "false"), f"{d.get('maj_mode')} ; {d.get('maj_pilotage')}"))
    # la clé ordres (1.7.0) posée : sa valeur ; hors forme : dite, avec le défaut qui s'applique
    mm = monde_maj(lg, ordres=True)
    r_, err = lire_lignes(mm, lg)
    d = cles_lignes(r_["lignes"]) if r_ else {}
    cas.append((f"{lg} : la clé ordres posée", r_ is not None and d.get("ordres") == "true", f"{d.get('ordres')}"))
    mm = monde_maj(lg, ordres="oui")
    r_, err = lire_lignes(mm, lg)
    d = cles_lignes(r_["lignes"]) if r_ else {}
    cas.append((f"{lg} : la clé ordres hors forme", r_ is not None and d.get("ordres") == T_["reg_hors_forme"].replace("{0}", "oui").replace("{1}", "false"), f"{d.get('ordres')}"))
    for cle_, val_, att_ in (("etat", False, "false"), ("etat", "oui", T_["reg_hors_forme"].replace("{0}", "oui").replace("{1}", "false")), ("pilotage_serveur", True, "true"),
                             ("pilotage_serveur", "oui", T_["reg_hors_forme"].replace("{0}", "oui").replace("{1}", "false")), ("arret_machine", True, "true"),
                             ("arret_machine", "oui", T_["reg_hors_forme"].replace("{0}", "oui").replace("{1}", "false"))):
        mm = monde_maj(lg, **{cle_: val_})
        r_, err = lire_lignes(mm, lg)
        d = cles_lignes(r_["lignes"]) if r_ else {}
        cas.append((f"{lg} : la clé {cle_} = {val_!r}", r_ is not None and d.get(cle_) == att_, f"{d.get(cle_)}"))
    # les clés du calque (1.4.0) posées : leur valeur ; hors forme : dit, avec le défaut qui s'applique
    bgd, bgp = os.path.join(tempfile.gettempdir(), "bg-du-banc"), os.path.join(tempfile.gettempdir(), "psql-du-banc")
    mm = monde_maj(lg, bg_actif=True, bg_dossier=bgd, bg_coalition="red", bg_psql=bgp)
    r_, err = lire_lignes(mm, lg)
    d = cles_lignes(r_["lignes"]) if r_ else {}
    cas.append((f"{lg} : clés du calque posées", r_ is not None and d.get("bg_actif") == "true" and d.get("bg_dossier") == bgd and d.get("bg_coalition") == "red"
                and d.get("bg_psql") == bgp, f"{ {k: v for k, v in d.items() if k.startswith('bg_')} }"))
    mm = monde_maj(lg, bg_actif="oui", bg_coalition="verte")
    r_, err = lire_lignes(mm, lg)
    d = cles_lignes(r_["lignes"]) if r_ else {}
    cas.append((f"{lg} : clés du calque hors forme", r_ is not None and d.get("bg_actif") == T_["reg_hors_forme"].replace("{0}", "oui").replace("{1}", "false")
                and d.get("bg_coalition") == T_["reg_hors_forme"].replace("{0}", "verte").replace("{1}", T_["bg_def_coalition"]), f"{d.get('bg_actif')} ; {d.get('bg_coalition')}"))
    # sans configuration lisible : le motif lisible
    for nom, contenu, motif in (("absente", None, T_["motif_fichier_absent"]), ("illisible", b"{", T_["motif_json"]), ("pas un objet", b"[1]", T_["motif_json"])):
        mm = monde_maj(lg)
        cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
        if contenu is None:
            os.remove(cfg_p)
        else:
            ecrire(cfg_p, contenu)
        r_, err = lire_lignes(mm, lg)
        cas.append((f"{lg} : configuration {nom} : le chemin et le motif lisible", r_ is not None and r_["lignes"] == [T_["reg_fichier"].replace("{0}", cfg_p), "", motif], f"{r_ and r_['lignes']}"))
    # lisible mais refusée (le dossier n'existe pas) : les clés, puis le refus
    mm = monde_maj(lg, dossier=os.path.join(mm.racine, "n-existe-pas"))
    r_, err = lire_lignes(mm, lg)
    d = cles_lignes(r_["lignes"]) if r_ else {}
    cas.append((f"{lg} : configuration lisible mais refusée : les clés lues et le refus", r_ is not None and d.get("jeton") == BUL + JETON[-4:] and r_["lignes"][-1].startswith(T_["ev_refusee"] + " : ") and T_["motif_dossier_absent"] in r_["lignes"][-1], f"{r_ and r_['lignes'][-1]}"))
# les faits de l'infobulle de la ligne « Envoi » : les mêmes qu'avant, le jeton masqué à la place de « présent », la racine Saved Games, le mode et le pilotage
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    mm = monde_maj(lg, saved_games=None, maj_mode="automatique", maj_pilotage=True)
    cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    cfg_j = json.load(open(cfg_p, encoding="utf-8"))
    cfg_j["saved_games"] = mm.sg
    open(cfg_p, "w", encoding="utf-8").write(json.dumps(cfg_j))
    s_, _ = mm.op([{"op": "etats", "instance": "DCS.server"}])
    e_ = etat(s_, 0, "envoi") if s_["ok"] else {"Faits": [], "FaitsFenetre": []}
    ff, fd = e_["FaitsFenetre"], e_["Faits"]
    oui = T_["oui"]
    cas.append((f"{lg} : infobulle « Envoi »", s_["ok"] and T_["fait_jeton_masque"].replace("{0}", BUL + JETON[-4:]) in ff and T_["fait_saved_games_cfg"].replace("{0}", mm.sg) in ff
                and T_["fait_maj_reglages"].replace("{0}", "automatique").replace("{1}", oui) in ff and T_["fait_config"].replace("{0}", cfg_p) in ff and T_["fait_jeton_present"] not in ff
                and not any(JETON in x for x in ff) and T_["fait_adresse"].replace("{0}", cfg_j["adresse"]) in ff and T_["fait_dossier"].replace("{0}", cfg_j["dossier"]) in ff,
                f"{ff}"))
    # 1.4.0 : l'infobulle de la ligne « Envoi » liste aussi les quatre clés du calque, avec « (défaut : ... ) » pour une clé absente
    lignes_bg = [x for x in ff if x.startswith("bg_")]
    cas.append((f"{lg} : infobulle « Envoi » : les quatre clés du calque, par défaut", s_["ok"] and sorted(k.split(" : ")[0].strip() for k in lignes_bg) == ["bg_actif", "bg_coalition", "bg_dossier", "bg_psql"]
                and all(v in "".join(lignes_bg) for v in dfl_bg(T_).values()), f"{lignes_bg}"))
    # le diagnostic ne change pas : « présent (jamais affiché) », ni jeton masqué, ni racine
    cas.append((f"{lg} : les faits du diagnostic sont ceux d'avant", T_["fait_jeton_present"] in fd and not any(BUL in x for x in fd)
                and fd == [T_["fait_config"].replace("{0}", cfg_p), T_["fait_adresse"].replace("{0}", cfg_j["adresse"]), T_["fait_dossier"].replace("{0}", cfg_j["dossier"]), T_["fait_jeton_present"]], f"{fd}"))
# la fenêtre : le bouton, la petite fenêtre, les infobulles (le code ; le rendu se juge sous Windows)
f_dlg = F.get("Show-DialogueReglages", "")
cas.append(("code : bouton « Réglages en place » dans la rangée de la mise à jour, infobulle sur FaitsFenetre", "New-BoutonMaj 'reglages_en_place'" in src_a and "BtnReglages.Add_Click({ Show-DialogueReglages })" in src_a
            and F.get("Update-Fenetre", "").count("FaitsFenetre") == 2 and ".Faits)" not in F.get("Update-Fenetre", "") and "$script:BtnReglages.Enabled = $libre" in F.get("Set-EtatBoutonsMaj", "")))
cas.append(("code : la petite fenêtre est modale, en lecture seule, même charte, et détruit son texte à la fermeture", all(x in f_dlg for x in ("FixedDialog", "ShowDialog($script:Form)", "ReadOnly = $true", "Papier", "Dispose()", "$script:DlgClair = $false", "$zone.Text = ''"))
            and "finally" in f_dlg and "Get-LignesReglagesEnPlace" in F.get("Update-DialogueReglages", "") and "-Clair $script:DlgClair" in F.get("Update-DialogueReglages", "")))
ajoute("réglages visibles : Réglages en place (V4)", "une petite fenêtre modale en lecture seule liste le chemin du fichier lu et chaque clé connue présente (adresse, jeton masqué, dossier, saved_games, purge_jours, stable_min, borne_extinction_s, maj_mode, maj_pilotage, ordres), une clé absente dit « (défaut : <valeur>) », une valeur hors forme le dit ; une configuration de la 1.2.0 s'y lit ; sans configuration lisible, le chemin et le motif lisible ; lisible mais refusée, les clés et le refus ; le bouton Afficher montre le jeton en clair dans la liste ; l'infobulle de la ligne « Envoi » gagne la racine Saved Games, le mode et le pilotage, et le jeton masqué à la place de « présent » (les faits du diagnostic ne changent pas) ; fr et en",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], (c[2] if len(c) > 2 else '')[:300]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- V5 : la liste grisée sous pilotage
cas = []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    for desc, etat_kw, mention in (("sans etat.json", None, T_["maj_pilote_mention"]), ("designee_mode vide", {"designee_mode": ""}, T_["maj_pilote_mention"]),
                                   ("designee_mode automatique", {"designee_mode": "automatique"}, T_["maj_pilote_mention_mode"].replace("{0}", T_["maj_mode_automatique"])),
                                   ("designee_mode prevenir", {"designee_mode": "prevenir"}, T_["maj_pilote_mention_mode"].replace("{0}", T_["maj_pilote_mode_manuel"]))):
        mm = monde_maj(lg, maj_mode="automatique", maj_pilotage=False)
        if etat_kw is not None:
            ecrire_etat_maj(mm, etat="a-jour", designee_version=V_INST, **etat_kw)
        cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
        octets0 = lire(cfg_p)
        s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "pilotage", "coche": True}, {"a": "actualiser"}]}])
        o_ = s_["sorties"][0]["r"]["observations"] if s_["ok"] else [{}, {}, {}]
        octets1 = lire(cfg_p)
        mm2 = monde_maj(lg, maj_mode="automatique", maj_pilotage=False)
        if etat_kw is not None:
            ecrire_etat_maj(mm2, etat="a-jour", designee_version=V_INST, **etat_kw)
        cfg_p2 = os.path.join(mm2.paquet, "envoi", "readyroom_envoi.json")
        octets20 = lire(cfg_p2)
        s2, _ = mm2.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "pilotage", "coche": True}, {"a": "pilotage", "coche": False}]}])
        o2 = s2["sorties"][0]["r"]["observations"] if s2["ok"] else [{}, {}, {}]
        octets21 = lire(cfg_p2)
        att_noms = [T_["maj_mode_prevenir"], T_["maj_mode_automatique"]]
        ok_ = (s_["ok"] and s2["ok"]
               and o_[0]["liste_active"] is True and o_[0]["mention_visible"] is False and o_[0]["liste_index"] == 1 and o_[0]["liste_valeurs"] == att_noms
               and o_[1]["liste_active"] is False and o_[1]["mention_visible"] is True and o_[1]["mention"] == mention and o_[1]["liste_index"] == 1 and o_[1]["pilotage"] is True
               and o_[2]["liste_active"] is False and o_[2]["mention"] == mention and o_[2]["liste_index"] == 1            # l'actualisation relit : toujours grisée
               and octets1 == octets0.replace(b'"maj_pilotage": false', b'"maj_pilotage": true')                          # seule la valeur de la case a changé, à l'octet
               and o2[2]["liste_active"] is True and o2[2]["mention_visible"] is False and o2[2]["mention"] == "" and o2[2]["liste_index"] == 1 and o2[2]["pilotage"] is False
               and octets21 == octets20)                                                                                 # décochée : la configuration revient à l'octet
        cas.append((f"{lg} : {desc}", ok_, f"coché : liste active {o_[1].get('liste_active')}, mention {o_[1].get('mention')!r} (attendu {mention!r}) ; fichier : seule la case change {octets1 == octets0.replace(b'\"maj_pilotage\": false', b'\"maj_pilotage\": true')} ; décoché : liste active {o2[2].get('liste_active')}, index {o2[2].get('liste_index')}, octets rendus {octets21 == octets20}"))
# le choix du mode, liste réactivée, puis le pilotage : la valeur gardée est écrite telle quelle
mm = monde_maj("fr", maj_mode="prevenir", maj_pilotage=False)
s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "liste_choisie", "index": 1}, {"a": "pilotage", "coche": True}, {"a": "pilotage", "coche": False}]}, {"op": "maj_reglages_lire"}])
o_ = s_["sorties"][0]["r"]["observations"] if s_["ok"] else [{}] * 4
cfg_f = json.load(open(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json"), encoding="utf-8"))
cas.append(("le mode choisi (automatique) est gardé quand la case est cochée puis décochée", s_["ok"] and o_[2]["liste_active"] is False and o_[2]["liste_index"] == 1 and o_[3]["liste_active"] is True and o_[3]["liste_index"] == 1
            and cfg_f["maj_mode"] == "automatique" and cfg_f["maj_pilotage"] is False, f"{o_[2].get('liste_index')} {o_[3].get('liste_index')} {cfg_f.get('maj_mode')} {cfg_f.get('maj_pilotage')}"))
cas.append(("code : Update-EtatListeMaj grise la liste (Enabled), montre la mention ; la case appelle Invoke-ChangementPilotage ; la mention suit le dernier bouton de la rangée",
            all(x in F.get("Update-EtatListeMaj", "") for x in ("ListeMaj.Enabled = (-not $pilote)", "MentionPilotage.Visible = $pilote", "Get-MentionPilotage")) and "CheckedChanged({ Invoke-ChangementPilotage })" in src_a
            and "MentionPilotage.Left = $x + 8" in F.get("Set-PositionBoutonsMaj", "") and "Update-EtatListeMaj" in F.get("Update-ReglagesMajFenetre", "")))
ajoute("réglages visibles : la liste du mode sous pilotage (V5)", "case « Mises à jour décidées par la Ready Room » cochée : la liste est grisée (sa valeur gardée, toujours écrite telle quelle : readyroom_envoi.json ne change que la valeur de la case, à l'octet) et une mention « décidé par la Ready Room » à côté, suivie de « : <mode> » quand maj\\etat.json porte un designee_mode non vide ; décochée : la liste se réactive avec la valeur gardée et le fichier revient à l'octet ; une actualisation relit l'état ; fr et en",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], (c[2] if len(c) > 2 else '')[:300]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- 1.9.0 (B1, B3) : la case « Piloter le serveur depuis la Ready Room », décochée au départ, écrite comme maj_pilotage
TEXTE_PS = {"fr": "Piloter le serveur depuis la Ready Room", "en": "Control the server from the Ready Room"}
AIDE_PS = {"fr": "Missions : charger, relancer, pause, reprise, arr\u00eat, pause automatique, d\u00e9p\u00f4t et suppression. Un pr\u00e9avis s'affiche aux joueurs. DCS (d\u00e9marrer, arr\u00eater) arrivera avec une prochaine version.",
           "en": "Missions: load, restart, pause, resume, stop, auto-pause, upload and delete. Players see a notice. DCS (start, stop) will come with a later version."}
LIGNE_PS = {"fr": ("Pilotage du serveur : oui", "Pilotage du serveur : non"), "en": ("Server control: yes", "Server control: no")}
cas = []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    cas.append((f"{lg} : les textes de la case, de l'infobulle et de la ligne de résumé", T_.get("pilotage_serveur_case") == TEXTE_PS[lg] and T_.get("pilotage_serveur_aide") == AIDE_PS[lg]
                and T_.get("fait_pilotage_serveur") == LIGNE_PS[lg][0].replace(T_["oui"], "{0}") and "ordres_case" not in T_ and "etat_case" not in T_,
                f"{T_.get('pilotage_serveur_case')!r} ; {T_.get('pilotage_serveur_aide')!r} ; {T_.get('fait_pilotage_serveur')!r}"))
    # sans la clé : décochée au départ, un geste sur le pilotage des mises à jour n'ajoute aucune clé (le fichier garde sa forme, à l'octet)
    mm = monde_maj(lg, maj_mode="automatique", maj_pilotage=False)
    cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    octets0 = lire(cfg_p)
    s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "pilotage", "coche": True}]}, {"op": "reglages_lire"}])
    o_ = s_["sorties"][0]["r"]["observations"] if s_["ok"] else [{}, {}]
    octets1 = lire(cfg_p)
    cas.append((f"{lg} : décochée au départ (sans la clé), un autre réglage n'écrit aucune des trois clés", s_["ok"] and o_[0]["pilotage_serveur"] is False and o_[1]["pilotage_serveur"] is False
                and not any(k_ in octets1 for k_ in (b'"pilotage_serveur"', b'"ordres"', b'"etat"'))
                and octets1 == octets0.replace(b'"maj_pilotage": false', b'"maj_pilotage": true') and s_["sorties"][1]["r"]["PilotageServeur"] is False, f"{[x.get('pilotage_serveur') for x in o_]} ; {octets1[-60:]!r}"))
    # cochée : écrite true, le message de confirmation et une ligne de résumé ; relue ; décochée : écrite false (la clé existe)
    mm = monde_maj(lg, maj_mode="prevenir", maj_pilotage=False)
    cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    octets0 = lire(cfg_p)
    s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "pilotage_serveur", "coche": True}, {"a": "actualiser"}, {"a": "pilotage_serveur", "coche": False}, {"a": "actualiser"}]}, {"op": "reglages_lire"}])
    o_ = s_["sorties"][0]["r"]["observations"] if s_["ok"] else [{}] * 5
    cfg_f = json.load(open(cfg_p, encoding="utf-8"))
    ok_msg = T_["maj_reglages_ok"].replace("{0}", "prevenir").replace("{1}", T_["non"]).replace("{2}", cfg_p)
    cas.append((f"{lg} : cochée, la clé est écrite (true), le message du pilotage et une ligne de plus ; décochée, false", s_["ok"] and o_[1]["pilotage_serveur"] is True and ok_msg in o_[1]["resultat"] and LIGNE_PS[lg][0] in o_[1]["resultat"]
                and o_[2]["pilotage_serveur"] is True and o_[3]["pilotage_serveur"] is False and ok_msg in o_[3]["resultat"] and LIGNE_PS[lg][1] in o_[3]["resultat"] and cfg_f.get("pilotage_serveur") is False
                and "ordres" not in cfg_f and "etat" not in cfg_f
                and all(cfg_f.get(k) == json.loads(octets0.decode("utf-8")).get(k) for k in ("adresse", "jeton", "dossier", "maj_mode", "maj_pilotage")) and s_["sorties"][1]["r"]["PilotageServeur"] is False,
                f"{[(x.get('pilotage_serveur'), (x.get('resultat') or '')[-60:]) for x in o_]} ; fichier {cfg_f}"))
    # la forme du fichier : cochée, seule la clé s'ajoute ; la valeur d'une clé déjà là est remplacée sur place
    mm = monde_maj(lg, maj_mode="automatique", maj_pilotage=False)
    cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    octets0 = lire(cfg_p)
    s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "pilotage_serveur", "coche": True}]}])
    octets1 = lire(cfg_p)
    mm2 = monde_maj(lg, maj_mode="automatique", maj_pilotage=False, pilotage_serveur=True)
    cfg_p2 = os.path.join(mm2.paquet, "envoi", "readyroom_envoi.json")
    octets20 = lire(cfg_p2)
    s2, _ = mm2.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "pilotage_serveur", "coche": False}]}])
    octets21 = lire(cfg_p2)
    o2 = s2["sorties"][0]["r"]["observations"] if s2["ok"] else [{}, {}]
    cas.append((f"{lg} : à l'octet : cochée la clé s'ajoute seule, une clé déjà posée change de valeur sur place ; la case relit la clé à l'ouverture", s_["ok"] and s2["ok"]
                and json.loads(octets1.decode("utf-8")) == {**json.loads(octets0.decode("utf-8")), "pilotage_serveur": True} and o2[0]["pilotage_serveur"] is True and o2[1]["pilotage_serveur"] is False
                and octets21 == octets20.replace(b'"pilotage_serveur": true', b'"pilotage_serveur": false') and b'"pilotage_serveur": false' in octets21, f"{octets1[-60:]!r} ; {octets21[-40:]!r}"))
    mm = monde_maj(lg, pilotage_serveur="oui")
    s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}]}, {"op": "reglages_lire"}])
    o_ = s_["sorties"][0]["r"]["observations"] if s_["ok"] else [{}]
    cas.append((f"{lg} : une clé hors forme : la case est décochée", s_["ok"] and o_[0]["pilotage_serveur"] is False and s_["sorties"][1]["r"]["PilotageServeur"] is False, f"{o_[0].get('pilotage_serveur')}"))
    for coche in (False, True):
        mm = monde_maj(lg, pilotage_serveur=coche)
        s_, _ = mm.op([{"op": "etats", "instance": "DCS.server"}])
        e_ = etat(s_, 0, "envoi") if s_["ok"] else {"FaitsFenetre": []}
        cas.append((f"{lg} : l'infobulle « Envoi » dit « {LIGNE_PS[lg][int(not coche)]} »", s_["ok"] and LIGNE_PS[lg][int(not coche)] in e_["FaitsFenetre"] and LIGNE_PS[lg][int(coche)] not in e_["FaitsFenetre"], f"{e_['FaitsFenetre'][-3:]}"))
cas.append(("code : la case est décochée au départ, à (16, 644), relue, écrite (-PilotageServeur), liée, avec son infobulle ; textes par clé",
            all(x in src_a for x in ("$script:CasePilotageServeur.Checked = $false", "$script:CasePilotageServeur.Location = New-Object System.Drawing.Point(16, 644)", "Set-CleTexte $script:CasePilotageServeur 'pilotage_serveur_case'", "$script:CasePilotageServeur.Add_CheckedChanged({ Invoke-ChangementPilotageServeur })"))
            and "$script:CasePilotageServeur.Checked = [bool]$r.PilotageServeur" in F.get("Update-ReglagesMajFenetre", "") and "-PilotageServeur $pilServeur" in F.get("Save-ReglagesDepuisFenetre", "") and "Save-ReglagesDepuisFenetre" in F.get("Invoke-ChangementPilotageServeur", "")
            and "$script:Info.SetToolTip($script:CasePilotageServeur, (T 'pilotage_serveur_aide'))" in F.get("Update-Textes", "")))
cas.append(("code : les cases de la 1.7.0 et de la 1.8.0 et leurs gestes ont disparu", not any(x in src_a for x in ("CaseOrdres", "CaseEtat", "Invoke-ChangementOrdres", "Invoke-ChangementEtat", "ordres_case", "etat_case"))))
cas.append(("code : mise en page sans recouvrement, la fenêtre garde sa taille : liste 614 à 638, cases 644 et 666, boutons de la mise à jour 692, mention 700, cadre 734, boutons d'action 872, résultat 916 et 940, pied 1056, fenêtre 1108",
            all(x in src_a for x in ("New-Object System.Drawing.Point(190, 614)", "New-Object System.Drawing.Point(16, 644)", "New-Object System.Drawing.Point(16, 692)", "New-Etiquette '' 400 700 200 16", "New-Object System.Drawing.Point(16, 734)",
                                     "New-Object System.Drawing.Point(16, 872)", "New-Object System.Drawing.Point(16, 940)", "New-Object System.Drawing.Point(0, 1056)", "New-Object System.Drawing.Size(800, 1108)"))
            and "Point(408, 644)" not in src_a and all(16 + len(TEXTE_PS[l_]) * 6.2 + 20 < 784 for l_ in ("fr", "en"))))
ajoute("assistant : la case « Piloter le serveur depuis la Ready Room » (1.9.0, B1, B3)", "une case décochée au départ, à la place des cases de la 1.7.0 et de la 1.8.0 (fr et en, avec son infobulle) ; écrite comme maj_pilotage dans la clé pilotage_serveur (à l'octet, hors forme : décochée), résumé et infobulle « Envoi » ; la fenêtre garde sa taille",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], (c[2] if len(c) > 2 else '')[:300]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- 1.14.0 : la case « Arrêter la machine depuis la Ready Room », sous « Piloter le serveur »
TEXTE_AM = {"fr": "Arr\u00eater la machine depuis la Ready Room", "en": "Shut down the machine from the Ready Room"}
AIDE_AM = {"fr": "Ferme DCS, envoie les enregistrements, puis \u00e9teint Windows. Les autres programmes ouverts se ferment sans enregistrer. R\u00e9serv\u00e9 aux administrateurs, chefs d'escadrille et adjoints.",
           "en": "Closes DCS, sends the recordings, then shuts Windows down. Other open programs close without saving. For administrators, flight leaders and their deputies only."}
LIGNE_AM = {"fr": ("Arr\u00eat de la machine : oui", "Arr\u00eat de la machine : non"), "en": ("Machine shutdown: yes", "Machine shutdown: no")}
cas = []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    cas.append((f"{lg} : les textes de la case, de l'infobulle et de la ligne de résumé", T_.get("arret_machine_case") == TEXTE_AM[lg] and T_.get("arret_machine_aide") == AIDE_AM[lg]
                and T_.get("fait_arret_machine") == LIGNE_AM[lg][0].replace(T_["oui"], "{0}"), f"{T_.get('arret_machine_case')!r} ; {T_.get('fait_arret_machine')!r}"))
    # sans les clés : grisée et décochée ; la case du pilotage cochée la dégrise, sans rien écrire d'elle
    mm = monde_maj(lg, maj_mode="automatique", maj_pilotage=False)
    cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    octets0 = lire(cfg_p)
    s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "arret_machine", "coche": True}, {"a": "pilotage_serveur", "coche": True}]}])
    o_ = s_["sorties"][0]["r"]["observations"] if s_["ok"] else [{}] * 3
    octets1 = lire(cfg_p)
    cas.append((f"{lg} : grisée sans le pilotage, dégrisée avec ; jamais écrite tant qu'elle est décochée sans clé (à l'octet)", s_["ok"] and o_[0]["arret_actif"] is False and o_[0]["arret_machine"] is False and o_[1]["arret_machine"] is False
                and o_[2]["arret_actif"] is True and o_[2]["arret_machine"] is False and b"arret_machine" not in octets1
                and json.loads(octets1.decode("utf-8")) == {**json.loads(octets0.decode("utf-8")), "pilotage_serveur": True}, f"{[(x.get('arret_actif'), x.get('arret_machine')) for x in o_]} ; {octets1[-60:]!r}"))
    # cochée : écrite ; relue ; la case du pilotage décochée la décoche et la grise, et les deux clés passent à false
    s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "arret_machine", "coche": True}, {"a": "actualiser"}, {"a": "pilotage_serveur", "coche": False}, {"a": "actualiser"}]}, {"op": "reglages_lire"}])
    o_ = s_["sorties"][0]["r"]["observations"] if s_["ok"] else [{}] * 5
    cfg_f = json.load(open(cfg_p, encoding="utf-8"))
    cas.append((f"{lg} : cochée elle s'écrit et se relit, la ligne de résumé la dit ; décocher le pilotage la décoche (false) et la grise", s_["ok"] and o_[1]["arret_machine"] is True and LIGNE_AM[lg][0] in o_[1]["resultat"]
                and o_[2]["arret_machine"] is True and o_[2]["arret_actif"] is True and o_[3]["arret_machine"] is False and o_[3]["arret_actif"] is False and LIGNE_AM[lg][1] in o_[3]["resultat"]
                and o_[4]["arret_machine"] is False and cfg_f.get("arret_machine") is False and cfg_f.get("pilotage_serveur") is False and s_["sorties"][1]["r"]["ArretMachine"] is False,
                f"{[(x.get('arret_actif'), x.get('arret_machine'), (x.get('resultat') or '')[-50:]) for x in o_]} ; {cfg_f}"))
    for nom_v, kw_, coche in (("une clé sans le pilotage", {"arret_machine": True}, False), ("une clé hors forme", {"pilotage_serveur": True, "arret_machine": "oui"}, False),
                              ("les deux clés", {"pilotage_serveur": True, "arret_machine": True}, True)):
        mm = monde_maj(lg, **kw_)
        s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}]}, {"op": "etats", "instance": "DCS.server"}])
        o_ = s_["sorties"][0]["r"]["observations"] if s_["ok"] else [{}]
        e_ = etat(s_, 1, "envoi") if s_["ok"] else {"FaitsFenetre": []}
        cas.append((f"{lg} : {nom_v} : la case et l'infobulle « Envoi »", s_["ok"] and o_[0]["arret_machine"] is coche and LIGNE_AM[lg][int(not coche)] in e_["FaitsFenetre"], f"{o_[0].get('arret_machine')} ; {e_['FaitsFenetre'][-3:]}"))
    mm = monde_maj(lg, pilotage_serveur=True, arret_machine=True)
    cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    s_, _ = mm.op([{"op": "installer", "instance": "DCS.server", "adresse": "http://127.0.0.1:9" + ROUTE, "jeton": "", "agent": False, "envoi": True}])
    c2 = json.load(open(cfg_p, encoding="utf-8"))
    cas.append((f"{lg} : une réinstallation garde la clé", s_["ok"] and c2.get("arret_machine") is True and c2.get("pilotage_serveur") is True, f"{s_['ok']} ; {c2.get('arret_machine')!r}"))
cas.append(("code : la case, sous celle du pilotage et décalée (34, 666), grisée et décochée au départ, relue, écrite (-ArretMachine), liée, avec son infobulle ; la mise à jour ne l'écrit pas",
            all(x in src_a for x in ("$script:CaseArretMachine.Checked = $false", "$script:CaseArretMachine.Enabled = $false", "$script:CaseArretMachine.Location = New-Object System.Drawing.Point(34, 666)", "Set-CleTexte $script:CaseArretMachine 'arret_machine_case'", "$script:CaseArretMachine.Add_CheckedChanged({ Save-ReglagesDepuisFenetre })"))
            and "$script:CaseArretMachine.Checked = [bool]$r.ArretMachine" in F.get("Update-ReglagesMajFenetre", "") and "-ArretMachine $arret" in F.get("Save-ReglagesDepuisFenetre", "")
            and "$script:Info.SetToolTip($script:CaseArretMachine, (T 'arret_machine_aide'))" in F.get("Update-Textes", "") and b"arret_machine" not in lire(os.path.join(RACINE, "envoi", "readyroom_maj.ps1"))))
ajoute("assistant : la case « Arrêter la machine depuis la Ready Room » (1.14.0)", "sous celle du pilotage, grisée et décochée sans elle (la décocher décoche la seconde) ; écrite dans arret_machine seulement si cochée ou déjà là ; fr et en, résumé, réinstallation",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], (c[2] if len(c) > 2 else '')[:300]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- 1.9.0 (B2) : l'assistant ne touche plus « ordres » ni « etat » : ni ajoutées, ni changées, ni retirées ; une réinstallation les garde
LIGNE_ORDRES = {"fr": ("Commandes de la Ready Room : oui", "Commandes de la Ready Room : non"), "en": ("Ready Room commands: yes", "Ready Room commands: no")}
LIGNE_ETAT = {"fr": ("\u00c9tat du serveur transmis : oui", "\u00c9tat du serveur transmis : non"), "en": ("Server state sent: yes", "Server state sent: no")}
cas = []
for lg in ("fr", "en"):
    for nom_v, v_o, v_e in (("true et false", True, False), ("false et true", False, True), ("hors forme", "oui", 1), ("hors forme, tableau et null", [True], None)):
        # v None : monde_maj retire la clé ; le null écrit est posé ensuite dans le fichier
        mm = monde_maj(lg, maj_mode="automatique", maj_pilotage=False, pilotage_serveur=False)
        cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
        c_ = json.load(open(cfg_p, encoding="utf-8"))
        c_["ordres"], c_["etat"] = v_o, v_e
        open(cfg_p, "w", encoding="utf-8").write(json.dumps(c_))
        octets0 = lire(cfg_p)
        s_, _ = mm.op([{"op": "fenetre", "jeton": JETON, "etapes": [{"a": "ouvrir"}, {"a": "pilotage", "coche": True}, {"a": "pilotage_serveur", "coche": True}]}])
        octets1 = lire(cfg_p)
        att_ = octets0.replace(b'"maj_pilotage": false', b'"maj_pilotage": true').replace(b'"pilotage_serveur": false', b'"pilotage_serveur": true')
        cas.append((f"{lg} : {nom_v} : changer d'autres cases ne touche ni ordres ni etat (à l'octet)", s_["ok"] and octets1 == att_, f"{octets1[-90:]!r}"))
        s_, _ = mm.op([{"op": "installer", "instance": "DCS.server", "adresse": "http://127.0.0.1:9" + ROUTE, "jeton": "", "agent": False, "envoi": True}])
        c2 = json.load(open(cfg_p, encoding="utf-8"))
        memes = lambda a_, b_: type(a_) is type(b_) and a_ == b_
        cas.append((f"{lg} : {nom_v} : une réinstallation garde les deux valeurs et pilotage_serveur", s_["ok"] and "ordres" in c2 and "etat" in c2 and memes(c2["ordres"], v_o) and memes(c2["etat"], v_e) and c2.get("pilotage_serveur") is True, f"{s_['ok']} ; {c2.get('ordres')!r} ; {c2.get('etat')!r} ; {c2.get('pilotage_serveur')!r}"))
    mm = monde_maj(lg)
    cfg_p = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    s_, _ = mm.op([{"op": "installer", "instance": "DCS.server", "adresse": "http://127.0.0.1:9" + ROUTE, "jeton": "", "agent": False, "envoi": True}])
    c2 = json.load(open(cfg_p, encoding="utf-8"))
    cas.append((f"{lg} : sans les clés, une réinstallation n'en ajoute aucune", s_["ok"] and not any(k_ in c2 for k_ in ("ordres", "etat", "pilotage_serveur")), f"{s_['ok']} ; {c2}"))
    for nom_v, kw_, att_o, att_e in (("sans les clés", {}, 0, 0), ("false", {"ordres": False, "etat": False}, 1, 1), ("hors forme", {"ordres": "oui", "etat": "oui"}, 1, 1)):
        mm = monde_maj(lg, **kw_)
        s_, _ = mm.op([{"op": "etats", "instance": "DCS.server"}])
        e_ = etat(s_, 0, "envoi") if s_["ok"] else {"FaitsFenetre": []}
        cas.append((f"{lg} : l'infobulle « Envoi », {nom_v}", s_["ok"] and LIGNE_ORDRES[lg][att_o] in e_["FaitsFenetre"] and LIGNE_ETAT[lg][att_e] in e_["FaitsFenetre"], f"{e_['FaitsFenetre'][-3:]}"))
    # désinstaller l'agent retire le dossier etat (B4)
    mm = monde_maj(lg)
    d_etat = os.path.join(mm.inst_chemin(), "Logs", "ReadyRoom", "etat")
    os.makedirs(d_etat, exist_ok=True)
    open(os.path.join(d_etat, "etat.txt"), "w").write("x")
    open(os.path.join(d_etat, "erreur.txt"), "w").write("x")          # 1.10.0 : le hook l'ecrit apres une erreur
    open(os.path.join(d_etat, "api.txt"), "w").write("x")             # 1.10.0 : et ce que l'API offre, au chargement
    i_ = re.escape(rel(mm.sg, mm.racine)) + r"/DCS\.server/"      # suppressions permises ici : le hook, les fichiers de l'agent, et (B4) le dossier etat avec etat.txt, erreur.txt et api.txt
    s_, _ = mm.op([{"op": "desinstaller", "instance": "DCS.server", "tache": False, "agent": True, "config": False, "enregistrements": False}],
                  supprimables=[i_ + r"Scripts/Hooks/readyroom_agent\.lua", i_ + r"Scripts/ReadyRoom(/readyroom_agent_(noyau|reglages)\.lua)?", i_ + r"Logs/ReadyRoom/etat(/(etat|erreur|api)\.txt)?"])
    cas.append((f"{lg} : la désinstallation de l'agent retire etat.txt, erreur.txt, api.txt et le dossier etat", s_["ok"] and s_["sorties"][0]["r"]["Ok"] and not os.path.exists(d_etat) and os.path.isdir(os.path.dirname(d_etat)), f"{os.path.exists(d_etat)}"))
    lignes_ok = s_["sorties"][0]["r"]["Lignes"]
    # X5 : le retrait du dossier etat en echec (etat.txt tenu) ne change ni la suite ni le verdict
    mm = monde_maj(lg)
    d_etat = os.path.join(mm.inst_chemin(), "Logs", "ReadyRoom", "etat")
    os.makedirs(d_etat, exist_ok=True)
    open(os.path.join(d_etat, "etat.txt"), "w").write("x")
    i_ = re.escape(rel(mm.sg, mm.racine)) + r"/DCS\.server/"
    s_, _ = mm.op([{"op": "desinstaller", "instance": "DCS.server", "tache": False, "agent": True, "config": False, "enregistrements": False, "etat_tenu": True}],
                  supprimables=[i_ + r"Scripts/Hooks/readyroom_agent\.lua", i_ + r"Scripts/ReadyRoom(/readyroom_agent_(noyau|reglages)\.lua)?"])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": False, "Lignes": []}
    cas.append((f"{lg} : retrait du dossier etat en échec : même verdict, mêmes lignes, l'agent retiré (X5)", r_["Ok"] and len(r_["Lignes"]) == len(lignes_ok)
                and os.path.exists(os.path.join(d_etat, "etat.txt")) and not os.path.exists(os.path.join(mm.inst_chemin(), "Scripts", "ReadyRoom")), f"Ok {r_['Ok']} ; {r_['Lignes']}"))
ajoute("assistant : « ordres » et « etat » ne sont plus touchés (1.9.0, B2)", "l'assistant ne les ajoute, ne les change ni ne les retire : changer une autre case laisse le fichier à l'octet hors cette case, une réinstallation garde leur valeur (hors forme comprise) ; l'infobulle « Envoi » dit la valeur appliquée ; la désinstallation de l'agent retire le dossier etat",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], (c[2] if len(c) > 2 else '')[:300]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- V6 : la version 1.3.1, la tâche et le chargeur inchangés
mj = json.load(open(os.path.join(RACINE, "maj.json"), encoding="utf-8"))
lua_noyau = lire(os.path.join(RACINE, "readyroom_agent_noyau.lua"), "r")
lua_charg = lire(os.path.join(RACINE, "readyroom_agent.lua"), "r")
inst_ps1 = lire(os.path.join(RACINE, "envoi", "installer_envoi.ps1"), "r").lstrip("﻿")
m_rev = re.search(r"(?m)^\$RevisionTache\s*=\s*(\d+)\b", inst_ps1)
m_chg = re.search(r'(?m)^local RR_CHARGEUR = "([^"]*)"', lua_charg)
m_vn = re.search(r'(?m)^local RR_VERSION = "([^"]*)"', lua_noyau)
m_vc = re.search(r'(?m)^local VERSION = "([^"]*)"', lua_noyau) or re.search(r'(?m)^\s*local VERSION = "([^"]*)"', lua_noyau)
mm = monde_maj()
s_, _ = mm.op([{"op": "diagnostic"}])
diag_v = s_["sorties"][0]["r"]["texte"] if s_["ok"] else ""
m_vctx = re.search(r"(?m)^\s*Version\s*=\s*'([^']*)'", lire(os.path.join(RACINE, "assistant", "noyau.ps1"), "r").lstrip("\ufeff"))      # New-Contexte
cas = [
    # addendum 1 (A5) : maj.json est comparé aux constantes du code ; seuls tache == 1 et chargeur == "1" sont écrits en dur (ils NE doivent PAS bouger)
    ("maj.json : version = RRA-V + RR_VERSION du noyau, noyau = RR_VERSION, tâche 1, chargeur \"1\" (clés exactes)",
     bool(m_vn) and set(mj) == {"version", "tache", "chargeur", "noyau"} and mj["noyau"] == m_vn.group(1) and mj["version"] == "RRA-V" + m_vn.group(1) and mj["tache"] == 1 and mj["chargeur"] == "1"),
    ("les constantes du code disent la même chose : RR_VERSION et VERSION du noyau Lua, version du contexte de l'assistant, révision de la tâche (installateur) = maj.json, chargeur = maj.json",
     bool(m_rev and m_chg and m_vn and m_vc and m_vctx) and m_rev.group(1) == str(mj["tache"]) and m_chg.group(1) == mj["chargeur"] and m_vn.group(1) == mj["noyau"] and m_vc.group(1) == mj["noyau"] and m_vctx.group(1) == mj["noyau"]),
    ("l'assistant se dit dans la version de maj.json (diagnostic : « Version de l'assistant : <noyau> »)", ("Version de l'assistant : " + mj["noyau"]) in diag_v),
    ("la révision de la tâche et celle du chargeur ne bougent pas : installer_envoi.ps1 et readyroom_agent.lua identiques à la 1.3.0 (empreintes)", all(sha_base.get(f) == sha256_fichier(os.path.join(RACINE, f)) for f in ("envoi/installer_envoi.ps1", "readyroom_agent.lua"))),
    ("le chargeur, les réglages, l'envoi et son module identiques à la 1.3.0 (empreintes)", all(sha_base.get(f) == sha256_fichier(os.path.join(RACINE, f)) for f in ("readyroom_agent.lua", "readyroom_agent_reglages.lua", "envoi/readyroom_envoi.ps1", "envoi/readyroom_maj.ps1", "envoi/readyroom_envoi.exemple.json"))),
]
ajoute("réglages visibles : la version 1.3.1 (V6)", "maj.json et les constantes du code (noyau Lua, contexte de l'assistant, installateur, chargeur) disent la même version (comparées, non recopiées ; seules la tâche 1 et le chargeur \"1\" sont écrits en dur) ; la révision de la tâche (1) et celle du chargeur (\"1\") ne changent pas (installateur, chargeur, réglages, envoi et son module identiques à la 1.3.0, à l'empreinte) ; la passe de mise à jour 1.3.0 vers 1.3.1 jouée au banc de l'envoi s'arrête à « installee », pas « manuelle » (porte « maj : la 1.3.1 depuis la 1.3.0 », banc/envoi/portes_maj.py)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[c[0] for c in cas if not c[1]] or 'aucun'} ; maj.json {mj} ; révision tâche {m_rev and m_rev.group(1)} ; chargeur {m_chg and m_chg.group(1)} ; RR_VERSION {m_vn and m_vn.group(1)}", all(c[1] for c in cas))

# -- le diagnostic, identique à celui de la base (arbre 0cb392b) : deux mondes jumeaux, l'un copié de la base, l'autre de l'arbre éprouvé
BASE_ARBRE = "0cb392b1ac98689262687a16ca5fd5435d977162"      # la base est désignée par son ARBRE
BASE_COMMITS = ("585a2fe04a6962ef20a12abcc7fd53c697def944", "b87a89a8344fa41d46ff501a8506e07a9f0cd524")     # privé, puis public : même arbre


def arbre_base():
    d = os.environ.get("AGENT_BASE")
    if d and os.path.isdir(d):
        return d, "AGENT_BASE"
    vus = []
    for sha in BASE_COMMITS:
        try:
            subprocess.run(["git", "-C", RACINE, "fetch", "--quiet", "--depth", "1", "origin", sha], check=True, capture_output=True, timeout=300)
            arbre = subprocess.run(["git", "-C", RACINE, "rev-parse", sha + "^{tree}"], check=True, capture_output=True, text=True, timeout=60).stdout.strip()
            if arbre != BASE_ARBRE:
                vus.append(f"{sha[:7]} : arbre {arbre[:7]}")
                continue
            dest = tempfile.mkdtemp(prefix="rrbase_")
            TMPS.append(dest)
            a = subprocess.run(["git", "-C", RACINE, "archive", "--format=tar", sha], capture_output=True, check=True, timeout=120)
            subprocess.run(["tar", "-x", "-C", dest], input=a.stdout, check=True, timeout=120)
            return dest, "git fetch " + sha[:7] + " (arbre " + BASE_ARBRE[:7] + ")"
        except Exception as ex:      # pas de dépôt, pas de réseau, commit absent de ce dépôt
            vus.append(f"{sha[:7]} : {type(ex).__name__}")
    return None, "base introuvable (" + " ; ".join(vus) + ")"


def diag_jumeau(src):
    mm = Monde(src=src)
    mm.hook_en_place()
    mm.config_paquet(adresse="http://127.0.0.1:9" + ROUTE, jeton=JETON)
    mm.tache()
    mm.rrlog("rr_a.rrlog", "envoye", 3 * H)
    mm.journal(["2026-11-26T01:00:01Z\tperiodique\trr_a.rrlog\tenvoye 201"])
    mm.monde["psscripts"] = os.path.join(mm.ctrl, "psscripts.ini")
    with open(mm.monde["psscripts"], "wb") as f:
        f.write(b"\xff\xfe" + ("[Shutdown]\r\n0CmdLine=" + os.path.join(mm.paquet, "envoi", "readyroom_envoi.ps1") + "\r\n").encode("utf-16-le"))
    mm.ecrire_monde()
    res = {}
    # redaté juste avant la comparaison : le masque n'admet que 3 h 00 à 3 h 05, et MAINTENANT date du début du banc (runner lent)
    p_rr = os.path.join(mm.inst_chemin("DCS.server"), "Logs", "ReadyRoom", "rr_a.rrlog")
    for f_ in (p_rr, p_rr + ".envoye"):
        os.utime(f_, (int(time.time()) - 3 * H,) * 2)
    for lg in ("fr", "en"):
        p = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(mm.paquet, "assistant", "assistant.ps1"), "-Diagnostic", "-Compte", COMPTE, "-Langue", lg],
                           cwd=mm.cwd, env=mm.env(), capture_output=True, timeout=300)
        sortie = (p.stdout + p.stderr).decode("utf-8", "replace").replace(mm.racine, "<MONDE>")
        if src == RACINE:
            sortie = sortie.replace(VER_PAQUET, "1.0.0")     # version 1.3.1 : le numéro de version (assistant, agent du paquet et agent posé) diffère de la base
        # addendum 2 : l'agent 1.1.0 est un chargeur + un noyau + des réglages ; son état dit en plus le chargeur et les réglages (deux faits, absents de la base)
        # addendum 4 : l'age du dernier enregistrement (« il y a 3 h 00 » / « 3 h 01 ») depend de l'instant ; masque nomme, voir masques_temps.py
        lignes_d = [l.rstrip() for l in sortie.replace("\r\n", "\n").split("\n")
                    if not l.startswith("Date (UTC)") and not (src == RACINE and re.search(r"Chargeur 1 ; noyau|Loader 1; core|R[ée]glages : |Settings: ", l))]
        if src == RACINE:
            # 1.3.0 : le 7e etat, « Mise a jour » (avec ses faits en retrait), n'existe pas dans la base : le seul bloc ecarte ; il est joue par ses propres portes
            garde, dedans = [], False
            for l in lignes_d:
                if re.match(r"\[[A-Z]+\] (Mise à jour|Update|Updates) :", l):
                    dedans = True
                    continue
                if dedans and l.startswith("    "):
                    continue
                dedans = False
                garde.append(l)
            lignes_d = garde
        res[lg] = (p.returncode, masques_temps.masquer(lignes_d))
    return res


base, d_base = arbre_base()
if base:
    avant_d = diag_jumeau(base)
    apres_d = diag_jumeau(RACINE)
    ident = {lg: avant_d[lg] == apres_d[lg] for lg in ("fr", "en")}
    if os.environ.get("RR_DEBUG_DIFF"):
        import difflib
        print("\n".join(difflib.unified_diff(avant_d["fr"][1], apres_d["fr"][1], lineterm="")), file=sys.stderr)
    h_ = {lg: hashlib.sha256("\n".join(apres_d[lg][1]).encode("utf-8")).hexdigest()[:12] for lg in ("fr", "en")}
    masque_vu = {lg: (sum(masques_temps.JETON_AGE in l for l in avant_d[lg][1]), sum(masques_temps.JETON_AGE in l for l in apres_d[lg][1])) for lg in ("fr", "en")}
    ajoute("diagnostic : identique à la base", f"-Diagnostic (fr et en) sur deux mondes jumeaux, l'un copié de la base (arbre {BASE_ARBRE[:7]}), l'autre de l'arbre éprouvé : même code de sortie, mêmes lignes (hors date ; le numéro de version 1.1.0 lu comme 1.0.0, et les deux faits « Chargeur… » et « Réglages… » de l'agent 1.1.0 écartés : les seules différences admises de la version 1.1.0), crédit en 2e ligne ; l'âge du dernier enregistrement (3 h 00 à 3 h 05) masqué : le seul fragment qui dépend de l'instant (addendum 4), masque présent dans chaque sortie",
           f"base obtenue par {d_base} ; codes base {avant_d['fr'][0]}/{avant_d['en'][0]}, éprouvé {apres_d['fr'][0]}/{apres_d['en'][0]} ; lignes fr {len(apres_d['fr'][1])} identiques : {ident['fr']}, "
           f"en {len(apres_d['en'][1])} identiques : {ident['en']} ; empreintes des sorties éprouvées (12 car.) : {h_} ; 2e ligne = crédit : {all(len(x[1]) > 1 and x[1][1] == CREDIT for x in apres_d.values())} ; masque de l'âge vu (base, éprouvé) : {masque_vu}",
           all(ident.values()) and all(a >= 1 and a == b for a, b in masque_vu.values()) and avant_d["fr"][0] == 0 and avant_d["en"][0] == 0 and len(apres_d["fr"][1]) > 20 and all(len(x[1]) > 1 and x[1][1] == CREDIT for x in apres_d.values())
           and sha256_fichier(os.path.join(base, "assistant", "assistant.ps1")) != sha256_fichier(os.path.join(RACINE, "assistant", "assistant.ps1")))
else:
    ajoute("diagnostic : identique à la base", f"-Diagnostic comparé à celui de la base (arbre {BASE_ARBRE[:7]}, commits {', '.join(c[:7] for c in BASE_COMMITS)})", d_base + " : ce banc a besoin d'un dépôt git qui connaît l'un de ces commits (git fetch origin), ou d'AGENT_BASE=<dossier de la base>", False)

# addendum 4 : le masque de l'âge, sous un décalage d'horloge simulé de part et d'autre d'une minute (les deux diagnostics à 3 h 00 et 3 h 01 passent ; une vraie différence échoue)
essais_t = masques_temps.essai()
ajoute("diagnostic : horloge", "deux diagnostics séparés par un changement de minute (3 h 00 / 3 h 01, fr et en) comparés égaux ; un âge hors de 3 h 00 à 3 h 05, une autre ligne ou une autre valeur reste une différence",
       f"{sum(1 for _, v in essais_t if v)}/{len(essais_t)} cas : " + " ; ".join(n for n, v in essais_t if not v) if not all(v for _, v in essais_t) else f"{len(essais_t)}/{len(essais_t)} cas OK",
       all(v for _, v in essais_t))

# ================================================================== version 1.4.0 : le calque Battleground (C1 a C4)
# L'assistant verifie le dossier de Battleground (C2), « Essaie la lecture » (C3), ecrit les reglages (C4) et montre le cadre (C1). Le faux psql du banc rend une lecture toute
# faite (les lignes de la fixture, sans base : la vraie base est celle de banc/envoi/portes_calque.py) et note ce qu'il recoit. Le mot de passe repérable du banc ne doit
# apparaitre dans aucune sortie : ni la ligne de verification, ni le resultat, ni le journal, ni un fichier ecrit.
MDP, MDP_URL = pg_banc.MDP_COMPTE, pg_banc.MDP_COMPTE_URL
JETONS_A_CHERCHER.update({MDP, MDP_URL, "MdpBanc-", "postgres://"})
FAUX_PSQL_SRC = os.path.join(ENVOI_BANC, "faux_psql.py")
SERV = fxb.SERVEUR
FIX_BG = fxb.construire()


def lecture_toute_faite(f=FIX_BG, serveur=SERV, ids_geo=None):
    """Ce que psql imprimerait pour ce serveur (le json_build_object du module) : les lignes de la fixture."""
    geo, mis = fxb.lignes_serveur(f, serveur)
    if ids_geo is not None:          # seulement ces lignes de geometrie (aucune mission)
        geo = [r for r in geo if r[0] in ids_geo]
        mis = []
    idm = {r[0] for r in mis}
    corps = {"geometry": [{"id": i, "time": t, "data": d} for (i, _s, d, t) in sorted(geo, key=lambda r: r[0])],
             "missions": [{"id": i, "time": t, "data": d} for (i, _s, d, t) in sorted(mis, key=lambda r: r[0])],
             "tasks": [{"id": i, "id_mission": im, "data": d} for (i, im, d) in sorted(f["taches"], key=lambda r: r[0]) if im in idm]}
    return (json.dumps(corps, ensure_ascii=False) + "\n").encode("utf-8")


def monde_bg(langue="fr", dossier=True, lua=True, psql=True, mode="sortie", config_bg=None, nom_serveur=SERV, lecture=None, texte_erreur="", fichiers_bg=None, lua_octets=None, lua_illisible=False, **cfg):
    """Un monde d'assistant avec un dossier de Battleground (config.json, ou les fichiers .json de fichiers_bg : nom -> objet JSON ou octets), serverSettings.lua dans l'instance, un faux psql et sa lecture toute faite."""
    mm = Monde(langue=langue)
    mm.hook_en_place()
    os.makedirs(os.path.join(mm.inst_chemin(), "Logs", "ReadyRoom"), exist_ok=True)
    mm.bg = os.path.join(mm.racine, "bg")
    mm.cp = os.path.join(mm.ctrl, "psql")           # sous ctrl : hors de l'audit des fichiers
    os.makedirs(mm.bg)
    os.makedirs(mm.cp)
    mm.psql = os.path.join(mm.racine, "bin", "psql")
    os.makedirs(os.path.dirname(mm.psql))
    shutil.copy(FAUX_PSQL_SRC, mm.psql)
    os.chmod(mm.psql, os.stat(mm.psql).st_mode | 0o111)
    ecrire(os.path.join(mm.cp, "lecture.json"), lecture if lecture is not None else lecture_toute_faite(serveur=nom_serveur))
    reglage = {"mode": mode, "fichier": os.path.join(mm.cp, "lecture.json"), "texte": texte_erreur}
    with open(os.path.join(mm.cp, "mode.json"), "w", encoding="utf-8") as f:
        json.dump(reglage, f)
    cfgbg = config_bg if config_bg is not None else {"database": "postgres://%s:%s@127.0.0.1:5432/%s" % (pg_banc.COMPTE, MDP_URL, pg_banc.BASE),
                                                     "servers": [{"dcsname": "Un autre serveur"}, {"dcsname": nom_serveur}]}
    if fichiers_bg is not None:
        for nom_f, contenu_f in fichiers_bg.items():
            ecrire(os.path.join(mm.bg, nom_f), contenu_f if isinstance(contenu_f, bytes) else json.dumps(contenu_f, ensure_ascii=False).encode("utf-8"))
    elif cfgbg is not False:
        ecrire(os.path.join(mm.bg, "config.json"), cfgbg if isinstance(cfgbg, bytes) else json.dumps(cfgbg, ensure_ascii=False).encode("utf-8"))
    if lua and lua_illisible:     # un fichier qui existe et ne se lit pas, pour root comme pour les autres : un lien vers /proc/self/mem (la lecture echoue, EIO)
        os.makedirs(os.path.join(mm.inst_chemin(), "Config"), exist_ok=True)
        os.symlink("/proc/self/mem", os.path.join(mm.inst_chemin(), "Config", "serverSettings.lua"))
    elif lua and lua_octets is not None:
        ecrire(os.path.join(mm.inst_chemin(), "Config", "serverSettings.lua"), lua_octets)
    elif lua:
        ecrire(os.path.join(mm.inst_chemin(), "Config", "serverSettings.lua"), ('cfg = {\n    ["name"] = "%s",\n    ["port"] = 10308,\n}\n' % nom_serveur.replace("\\", "\\\\").replace('"', '\\"')).encode("utf-8"))
    c = {}
    if dossier:
        c["bg_dossier"] = mm.bg
    if psql:
        c["bg_psql"] = mm.psql
    c.update(cfg)
    mm.config_paquet(**c)
    mm.tache()
    mm.processus(("DCS_server", 2 * H))
    mm.env_extra["RR_FAUX_PSQL"] = mm.cp
    return mm


def appels_psql(mm):
    p = os.path.join(mm.cp, "appels.jsonl")
    return [json.loads(l) for l in open(p, encoding="utf-8")] if os.path.exists(p) else []


def config_texte(mm):
    return lire(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json"), "r")


def sans_mdp(*textes):
    return not any(("MdpBanc" in t_ or MDP in t_ or MDP_URL in t_ or "postgres://" in t_) for t_ in textes)


ATT_BLEU, IGN_BLEU = refbg.attendu(FIX_BG, SERV, "blue")
ATT_ROUGE, IGN_ROUGE = refbg.attendu(FIX_BG, SERV, "red")
NB_BLEU, NB_ROUGE = len(ATT_BLEU), len(ATT_ROUGE)


def phrase_essai(T_, n, coalition, ign, images=None):
    """images : None (pas de dossier d'images : « sans images ») ou (nombre d'images, nombre d'ignorees)."""
    return _phrase_essai(T_, n, coalition, ign) + " \u00b7 " + (T_["bg_img_sans"] if images is None else (T_["bg_img_un"] if images[0] == 1 else T_["bg_img_n"].replace("{0}", str(images[0])))
                                                             + ("" if images[1] == 0 else " " + (T_["bg_imgign_un"] if images[1] == 1 else T_["bg_imgign_n"].replace("{0}", str(images[1])))))


def _phrase_essai(T_, n, coalition, ign):
    nom = T_["bg_coal_bleue"] if coalition == "blue" else T_["bg_coal_rouge"]
    if n == 0:
        t_ = T_["bg_essai_zero"].replace("{0}", nom)
    elif n == 1:
        t_ = T_["bg_essai_un"].replace("{0}", nom)
    else:
        t_ = T_["bg_essai_n"].replace("{0}", str(n)).replace("{1}", nom)
    if ign == 1:
        t_ += " " + T_["bg_ign_un"]
    elif ign > 1:
        t_ += " " + T_["bg_ign_n"].replace("{0}", str(ign))
    return t_


# ---- 1.4.2 : serverSettings.lua sous la forme de DCSServerBot (la fixture du lot, a l'octet), le pourquoi sous le champ
LUA_DSB = open(os.path.join(ici, "..", "envoi", "serverSettings_dcsserverbot.lua"), "rb").read()
NOM_DSB = "-- Serveur Exemple --"
MDP_DSB = "mot-de-passe-exemple"
LUA_SANS_NOM = b'cfg = {\n\tcurrent = 4,\n\tadvanced = {\n\t\tname = "Faux",\n\t},\n\tpassword = "mot-de-passe-exemple",\n\tport = 10304,\n}\n'


def CHEMIN_LUA(mm_):
    return os.path.join(mm_.inst_chemin(), "Config", "serverSettings.lua")


# ---- C2 : la verification du dossier, en une ligne, sans mot de passe, sans connexion a la base
cas, vus = [], []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    mm = monde_bg(lg)
    s_, d_, brut_ = mm.jouer([{"op": "bg_verif", "dossier": mm.bg, "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"ligne": "", "config": False, "serveur": False, "psql": False}
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    base_att = "%s@127.0.0.1:5432/%s" % (pg_banc.COMPTE, pg_banc.BASE)
    cas.append((f"{lg} : tout est là : config.json, la base sans mot de passe, le serveur DCS dans servers, psql", s_["ok"] and r_["config"] and r_["serveur"] and r_["psql"]
                and r_["ligne"].startswith(T_["bg_v_config_ok"].replace("{0}", "config.json")) and T_["bg_v_base"].replace("{0}", base_att) in r_["ligne"] and T_["bg_v_serveur_ok"].replace("{0}", SERV) in r_["ligne"]
                and T_["bg_v_psql_ok"] in r_["ligne"] and "\n" not in r_["ligne"], r_["ligne"]))
    cas.append((f"{lg} : psql n'est pas lancé, aucune connexion à la base (le faux psql n'a rien reçu)", not appels_psql(mm) and not d_, f"{len(appels_psql(mm))} appel(s), fichiers changés {len(d_)}"))
    pire = [("dossier vide", dict(), "", T_["bg_v_aucun"], None),
            ("dossier sans config.json", dict(config_bg=False), None, T_["bg_v_sans_conf"], None),
            ("config.json illisible", dict(config_bg=b"{pas du json"), None, T_["bg_v_sans_conf"], None),
            ("sans clé database", dict(config_bg={"servers": [{"dcsname": SERV}]}), None, T_["bg_v_sans_conf"], None),
            ("database d'une autre forme (mysql://)", dict(config_bg={"database": "mysql://u:%s@h/b" % MDP_URL, "servers": [{"dcsname": SERV}]}), None, T_["bg_v_sans_conf"], None),
            ("dossier introuvable", dict(), os.path.join(tempfile.gettempdir(), "rrassistant-nulle-part"), T_["bg_v_dossier"], None),
            ("le serveur DCS n'est pas dans servers", dict(config_bg={"database": "postgres://u:%s@h/b" % MDP_URL, "servers": [{"dcsname": "Un autre"}]}), None, T_["bg_v_serveur_absent"].replace("{0}", SERV), None),
            ("serverSettings.lua absent : le chemin cherché est dit", dict(lua=False), None, lambda m_: T_["bg_v_sv_absent"].split("{0}")[0] + CHEMIN_LUA(m_), None),
            ("serverSettings.lua illisible : le chemin est dit", dict(lua_illisible=True), None, lambda m_: T_["bg_v_sv_illisible"].replace("{0}", CHEMIN_LUA(m_)), None),
            ("serverSettings.lua sans nom (une sous-table en a un)", dict(lua_octets=LUA_SANS_NOM), None, lambda m_: T_["bg_v_sv_sans_nom"].replace("{0}", CHEMIN_LUA(m_)), None),
            ("serverSettings.lua vide", dict(lua_octets=b""), None, lambda m_: T_["bg_v_sv_sans_nom"].replace("{0}", CHEMIN_LUA(m_)), None),
            ("psql introuvable", dict(psql=False), None, T_["bg_v_psql_absent"], None)]
    for nom, kw, dossier, morceau, _ in pire:
        mm2 = monde_bg(lg, **kw)
        s2, d2, brut2 = mm2.jouer([{"op": "bg_verif", "dossier": mm2.bg if dossier is None else dossier, "instance": "DCS.server"}])
        r2 = s2["sorties"][0]["r"] if s2["ok"] else {"ligne": "?"}
        vus.append(brut2 + json.dumps(s2, ensure_ascii=False))
        if callable(morceau):
            morceau = morceau(mm2)
        cas.append((f"{lg} : {nom}", s2["ok"] and morceau in r2["ligne"] and not appels_psql(mm2), r2["ligne"]))
    # la forme de DCSServerBot (la fixture du lot, a l'octet) : le serveur est trouve dans servers, le nom lu est celui de la racine
    for nom, octets in (("forme DCSServerBot (LF)", LUA_DSB), ("forme DCSServerBot (CRLF)", LUA_DSB.replace(b"\n", b"\r\n"))):
        mm2 = monde_bg(lg, lua_octets=octets, nom_serveur=NOM_DSB)
        s2, d2, brut2 = mm2.jouer([{"op": "bg_verif", "dossier": mm2.bg, "instance": "DCS.server"}])
        r2 = s2["sorties"][0]["r"] if s2["ok"] else {"ligne": "?", "serveur": False}
        vus.append(brut2 + json.dumps(s2, ensure_ascii=False))
        cas.append((f"{lg} : {nom} : « trouvé dans servers »", s2["ok"] and r2["serveur"] and T_["bg_v_serveur_ok"].replace("{0}", NOM_DSB) in r2["ligne"] and not appels_psql(mm2) and not d2, r2["ligne"]))
cas.append(("jamais le mot de passe ni l'adresse database, dans aucune ligne", sans_mdp(*vus), ""))
cas.append(("jamais le mot de passe du serveur (serverSettings.lua), dans aucune ligne", MDP_DSB not in "".join(vus), ""))
TEXTE_VU.extend(vus)
ajoute("calque : vérification du dossier (C2)", "une ligne sous le champ : config.json trouvé et lisible, la base sous la forme <compte>@<hôte>:<port>/<base> sans mot de passe, le serveur DCS de cette instance trouvé ou non dans servers, psql trouvé ou « psql introuvable » ; dossier vide, sans config.json, config.json illisible, sans clé database, database d'une autre forme, serveur absent de servers, serverSettings.lua absent, psql introuvable : chacun le dit ; aucune connexion à la base (psql n'est pas lancé) ; fr et en ; jamais le mot de passe ni l'adresse database",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2][:200]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- C3 : « Essayer la lecture » : B2 a B4 sans rien envoyer ni rien ecrire
cas, vus = [], []
srv_c3 = serveur()
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    for cote, att_n, att_i in (("blue", NB_BLEU, IGN_BLEU), ("red", NB_ROUGE, IGN_ROUGE)):
        mm = monde_bg(lg, adresse=srv_c3.adresse)
        s_, d_, brut_ = mm.jouer([{"op": "bg_essai", "dossier": mm.bg, "coalition": cote, "instance": "DCS.server"}])
        r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": False, "Lignes": ["?"]}
        vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
        a_ = appels_psql(mm)
        cas.append((f"{lg} : coalition {cote} : le compte, avec les ignorés", s_["ok"] and r_["Ok"] and r_["Lignes"] == [phrase_essai(T_, att_n, cote, att_i)], f"{r_['Lignes']} (attendu {att_n} objets, {att_i} ignorés)"))
        cas.append((f"{lg} : coalition {cote} : rien d'écrit sur le disque, un seul psql, le mot de passe dans son environnement seul",
                    not d_ and len(a_) == 1 and a_[0]["pg"].get("PGPASSWORD") == MDP and MDP not in " ".join(a_[0]["argv"]) and MDP_URL not in " ".join(a_[0]["argv"]) and MDP not in a_[0]["entree"]
                    and a_[0]["pg"].get("PGOPTIONS") == "-c default_transaction_read_only=on", f"fichiers changés {sorted(d_)} ; appels {len(a_)}"))
    # un seul dessin et un ignoré (singulier), aucun dessin (calque vide), aucune coalition choisie
    mm = monde_bg(lg, adresse=srv_c3.adresse, lecture=lecture_toute_faite(ids_geo=(101, 111)))
    s_, d_, brut_ = mm.jouer([{"op": "bg_essai", "dossier": mm.bg, "coalition": "blue", "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Lignes": ["?"]}
    vus.append(brut_)
    sub, sub_ign = refbg.attendu(dict(FIX_BG, geometrie=[r for r in FIX_BG["geometrie"] if r[0] in (101, 111)], missions=[], taches=[]), SERV, "blue")
    cas.append((f"{lg} : un dessin et un ignoré : le singulier", (len(sub), sub_ign) == (1, 1) and r_["Lignes"] == [phrase_essai(T_, 1, "blue", 1)], f"{r_['Lignes']} (référence : {len(sub)} objet, {sub_ign} ignoré)"))
    mm = monde_bg(lg, adresse=srv_c3.adresse, lecture=lecture_toute_faite(ids_geo=()))
    s_, d_, brut_ = mm.jouer([{"op": "bg_essai", "dossier": mm.bg, "coalition": "blue", "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Lignes": ["?"]}
    vus.append(brut_)
    cas.append((f"{lg} : aucun dessin : un calque vide partirait", r_["Lignes"] == [phrase_essai(T_, 0, "blue", 0)], f"{r_['Lignes']}"))
    echecs = [("aucune coalition choisie", dict(), "", T_["bg_m_coalition"], False),
              ("dossier sans config.json", dict(config_bg=False), "blue", T_["bg_m_aucun"], False),
              ("config.json illisible", dict(config_bg=b"{x"), "blue", T_["bg_m_aucun"], False),
              ("sans clé database", dict(config_bg={"servers": []}), "blue", T_["bg_m_aucun"], False),
              ("serveur DCS absent de servers", dict(config_bg={"database": "postgres://u:p@h/b", "servers": [{"dcsname": "x"}]}), "blue", T_["bg_m_sv_absent_servers"].replace("{0}", SERV), False),
              ("serverSettings.lua absent : le chemin cherché", dict(lua=False), "blue", lambda m_: T_["bg_m_sv_absent"].split("{0}")[0] + CHEMIN_LUA(m_), False),
              ("serverSettings.lua illisible", dict(lua_illisible=True), "blue", lambda m_: T_["bg_m_sv_illisible"].replace("{0}", CHEMIN_LUA(m_)), False),
              ("serverSettings.lua sans nom", dict(lua_octets=LUA_SANS_NOM), "blue", lambda m_: T_["bg_m_sv_sans_nom"].replace("{0}", CHEMIN_LUA(m_)), False),
              ("psql introuvable", dict(psql=False), "blue", T_["bg_m_psql"], False),
              ("psql qui sort en erreur (le mot de passe dans son texte)", dict(mode="erreur", texte_erreur='psql: error: connection to server at "127.0.0.1", port 5432 failed: FATAL: password authentication failed for user "' + pg_banc.COMPTE + '" ' + MDP + " " + MDP_URL), "blue",
               T_["bg_m_connexion"].replace(" ({0})", "").replace("({0})", ""), True),
              ("table absente", dict(mode="erreur", texte_erreur='ERROR:  relation "bg_task" does not exist'), "blue", T_["bg_m_table"].replace(" ({0})", "").replace("({0})", ""), True),
              ("une sortie illisible", dict(lecture=b"pas du json\n"), "blue", T_["bg_m_json"], False)]
    for nom, kw, cote, morceau, avec_detail in echecs:
        mm = monde_bg(lg, adresse=srv_c3.adresse, **kw)
        s_, d_, brut_ = mm.jouer([{"op": "bg_essai", "dossier": mm.bg, "coalition": cote, "instance": "DCS.server"}])
        r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": True, "Lignes": ["?"]}
        vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
        ligne = " ".join(r_["Lignes"])
        if callable(morceau):
            morceau = morceau(mm)
        cas.append((f"{lg} : échec « {nom} » : le motif lisible", s_["ok"] and not r_["Ok"] and ligne.startswith(T_["bg_essai_echec"].replace("{0}", "")) and morceau.rstrip(".") in ligne and not d_, ligne[:160]))
    # la forme de DCSServerBot : « Essayer la lecture » compte les dessins
    mm = monde_bg(lg, adresse=srv_c3.adresse, lua_octets=LUA_DSB, nom_serveur=NOM_DSB)
    s_, d_, brut_ = mm.jouer([{"op": "bg_essai", "dossier": mm.bg, "coalition": "blue", "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": False, "Lignes": ["?"]}
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    a_ = appels_psql(mm)
    cas.append((f"{lg} : forme DCSServerBot : la lecture compte les dessins, le serveur lu est « {NOM_DSB} »", s_["ok"] and r_["Ok"] and not d_ and len(a_) == 1 and ("srv=" + NOM_DSB.encode().hex()) in a_[0]["argv"], f"{r_['Lignes']} ; appels {len(a_)}"))
cas.append(("rien n'est parti : le faux serveur de la Ready Room n'a reçu aucune requête (ni calque, ni .rrlog)", not srv_c3.recus, f"{len(srv_c3.recus)} requête(s)"))
cas.append(("jamais le mot de passe ni l'adresse database, dans aucune sortie", sans_mdp(*vus), ""))
cas.append(("jamais le mot de passe du serveur (serverSettings.lua), dans aucune sortie", MDP_DSB not in "".join(vus) and MDP_DSB not in json.dumps(appels_psql(mm)), ""))
TEXTE_VU.extend(vus)
srv_c3.arreter()
ajoute("calque : « Essayer la lecture » (C3)", "la lecture et la conversion de l'envoi, sans rien envoyer : « 66 dessins de la coalition bleue prêts à partir (6 ignorés) » (les nombres de la conversion de référence, fr et en, bleu et rouge, singulier, aucun dessin), ou le motif lisible (aucune coalition, dossier, config.json, database, serveur DCS, psql introuvable, erreur de psql, table absente, sortie illisible) ; rien d'écrit sur le disque, aucune requête vers la Ready Room, un seul psql (mot de passe dans son environnement seul, base en lecture seule) ; jamais le mot de passe",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2][:200]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- 1.5.0, F1 et F2 : le dossier des images (assets_path_external), sous le champ et dans « Essayer la lecture »
cas, vus = [], []
srv_f12 = serveur()
CSF = "$CURRENT_SERV/files/"
PNG_F = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
dos_img = tempfile.mkdtemp(prefix="rrassistant_imgs_")
TMPS.append(dos_img)
ecrire(os.path.join(dos_img, "a.png"), PNG_F + b"a")
ecrire(os.path.join(dos_img, "b.png"), PNG_F + b"b")
ecrire(os.path.join(dos_img, "texte.png"), b"pas une image\n")
FIX_IMG = dict(FIX_BG, geometrie=FIX_BG["geometrie"] + [
    fxb.row(2001, "blue", "markpoint", "Dessin image 1", "Pilote 1", "2026-12-12 20:50:00", posPoint=[35.4, 36.1], screenshot=[CSF + "a.png", CSF + "texte.png", CSF + "absente.png"]),
    fxb.row(2002, "blue", "markpoint", "Dessin image 2", "Pilote 1", "2026-12-12 20:51:00", posPoint=[35.5, 36.2], screenshot=[CSF + "b.png"])])
FIX_IMG1 = dict(FIX_BG, geometrie=FIX_BG["geometrie"] + [fxb.row(2001, "blue", "markpoint", "Dessin image 1", "Pilote 1", "2026-12-12 20:50:00", posPoint=[35.4, 36.1], screenshot=[CSF + "a.png"])])
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    base_att = "%s@127.0.0.1:5432/%s" % (pg_banc.COMPTE, pg_banc.BASE)
    for etiq, mode in (("trouvé", "ok"), ("introuvable", "absent"), ("pas de dossier d'images", "sans")):
        mm = monde_bg(lg)
        d_img = os.path.join(mm.racine, "imgs")
        if mode == "ok":
            os.makedirs(d_img)
        cf = {"database": "postgres://%s:%s@127.0.0.1:5432/%s" % (pg_banc.COMPTE, MDP_URL, pg_banc.BASE), "servers": [{"dcsname": SERV}]}
        if mode != "sans":
            cf["assets_path_external"] = d_img
        ecrire(os.path.join(mm.bg, "config.json"), json.dumps(cf).encode("utf-8"))
        s_, d_, brut_ = mm.jouer([{"op": "bg_verif", "dossier": mm.bg, "instance": "DCS.server"}])
        r_ = s_["sorties"][0]["r"] if s_["ok"] else {"ligne": "?"}
        vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
        att_ = {"ok": T_["bg_v_img_ok"], "absent": T_["bg_v_img_absent"].replace("{0}", d_img), "sans": T_["bg_v_img_sans"]}[mode]
        lg_ = r_["ligne"]
        cas.append((f"{lg} : ligne sous le champ, dossier d'images {etiq}", s_["ok"] and att_ in lg_ and base_att in lg_ and lg_.index(att_) > lg_.index(T_["bg_v_base"].replace("{0}", base_att))
                    and T_["bg_v_psql_ok"] in lg_ and "\n" not in lg_ and not appels_psql(mm) and not d_, lg_))
    for etiq, f_, att_i in (("deux images et deux ignorées (type refusé, absente)", FIX_IMG, (2, 2)), ("une image, aucune ignorée (le singulier)", FIX_IMG1, (1, 0)), ("sans dossier d'images", FIX_IMG1, None)):
        cfg_ = {"database": "postgres://%s:%s@127.0.0.1:5432/%s" % (pg_banc.COMPTE, MDP_URL, pg_banc.BASE), "servers": [{"dcsname": SERV}]}
        if att_i is not None:
            cfg_["assets_path_external"] = dos_img
        mm = monde_bg(lg, adresse=srv_f12.adresse, config_bg=cfg_, lecture=lecture_toute_faite(f=f_))
        s_, d_, brut_ = mm.jouer([{"op": "bg_essai", "dossier": mm.bg, "coalition": "blue", "instance": "DCS.server"}])
        r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": False, "Lignes": ["?"]}
        vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
        n_ = NB_BLEU + (2 if f_ is FIX_IMG else 1)
        cas.append((f"{lg} : « Essayer la lecture » : {etiq}", s_["ok"] and r_["Ok"] and r_["Lignes"] == [phrase_essai(T_, n_, "blue", IGN_BLEU, att_i)] and not d_ and len(appels_psql(mm)) == 1,
                    f"{r_['Lignes']}"))
cas.append(("rien n'est parti : aucune requête vers la Ready Room (ni calque, ni image)", not srv_f12.recus, f"{len(srv_f12.recus)} requête(s)"))
cas.append(("jamais le mot de passe ni l'adresse database, dans aucune sortie", sans_mdp(*vus), ""))
TEXTE_VU.extend(vus)
srv_f12.arreter()
ajoute("calque : le dossier des images (1.5.0, F1, F2)", "sous le champ, après la ligne de la base : « dossier d'images trouvé », « dossier d'images introuvable : <chemin> » ou « pas de dossier d'images dans la configuration (assets_path_external) » (fr et en) ; « Essayer la lecture » ajoute « · n images » et « (m ignorées) » (le singulier compris), ou « · sans images » ; il lit et hache les images comme le passage et n'envoie rien (aucune requête, rien d'écrit)",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2][:200]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- 1.4.1, C1 et C2 : la configuration de Battleground, quel que soit son nom : la ligne sous le champ, « Essayer la lecture », le titre du dialogue, le texte de « plusieurs »
cas, vus = [], []
MDP_E_A, MDP_E_B = "MdpEcarteA-0001", "MdpEcarteB-0002"
JETONS_A_CHERCHER.update({MDP_E_A, MDP_E_B})
URL_BG = "postgres://%s:%s@127.0.0.1:5432/%s" % (pg_banc.COMPTE, MDP_URL, pg_banc.BASE)


def conf_bg(url, noms):
    return {"database": url, "servers": [{"dcsname": n, "extra": 1} for n in noms], "autres_cles": {"x": [1, 2]}}


srv_c1 = serveur()
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    base_att = "%s@127.0.0.1:5432/%s" % (pg_banc.COMPTE, pg_banc.BASE)
    # DCSBattleground.json seul : « <nom> trouvé », puis la suite inchangée
    mm = monde_bg(lg, fichiers_bg={"DCSBattleground.json": conf_bg(URL_BG + "?sslmode=disable", ["Un autre serveur", SERV])}, adresse=srv_c1.adresse)
    s_, d_, brut_ = mm.jouer([{"op": "bg_verif", "dossier": mm.bg, "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"ligne": "", "config": False, "serveur": False, "psql": False}
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    debut = T_["bg_v_config_ok"].replace("{0}", "DCSBattleground.json")
    cas.append((f"{lg} : DCSBattleground.json seul : la ligne commence par « {debut} », puis la base sans mot de passe, le serveur DCS, psql",
                s_["ok"] and r_["ligne"].startswith(debut) and r_["config"] and r_["serveur"] and r_["psql"] and T_["bg_v_base"].replace("{0}", base_att) in r_["ligne"]
                and T_["bg_v_serveur_ok"].replace("{0}", SERV) in r_["ligne"] and T_["bg_v_psql_ok"] in r_["ligne"] and "config.json" not in r_["ligne"] and "\n" not in r_["ligne"]
                and not appels_psql(mm) and not d_, r_["ligne"]))
    # « Essayer la lecture » avec ce fichier : le compte habituel
    s_, d_, brut_ = mm.jouer([{"op": "bg_essai", "dossier": mm.bg, "coalition": "blue", "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": False, "Lignes": ["?"]}
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    a_ = appels_psql(mm)
    cas.append((f"{lg} : DCSBattleground.json seul : « Essayer la lecture » donne le compte, un seul psql avec le mot de passe de ce fichier, rien d'écrit",
                s_["ok"] and r_["Ok"] and r_["Lignes"] == [phrase_essai(T_, NB_BLEU, "blue", IGN_BLEU)] and len(a_) == 1 and a_[0]["pg"].get("PGPASSWORD") == MDP and not d_, f"{r_['Lignes']} ; appels {len(a_)}"))
    # plusieurs valides : le nom du serveur DCS choisit, le premier fichier ne l'emporte pas
    mm = monde_bg(lg, fichiers_bg={"a_autre.json": conf_bg("postgres://u:%s@h:5432/b" % MDP_E_A, ["Un autre serveur"]), "b_ce_serveur.json": conf_bg(URL_BG, [SERV])})
    s_, d_, brut_ = mm.jouer([{"op": "bg_verif", "dossier": mm.bg, "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"ligne": "", "config": False, "serveur": False}
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    cas.append((f"{lg} : deux valides, un seul nomme le serveur DCS : la ligne dit celui-là", s_["ok"] and r_["ligne"].startswith(T_["bg_v_config_ok"].replace("{0}", "b_ce_serveur.json")) and r_["serveur"] and "a_autre.json" not in r_["ligne"] and not appels_psql(mm), r_["ligne"]))
    # plusieurs valides, bases différentes, aucun ne nomme le serveur : le texte de « plusieurs », avec les noms des fichiers, et rien d'autre
    deux = {"a_base.json": conf_bg("postgres://u:%s@h:5432/ba" % MDP_E_A, ["X"]), "b_base.json": conf_bg("postgres://u:%s@h:5432/bb" % MDP_E_B, ["Y"])}
    mm = monde_bg(lg, fichiers_bg=deux, adresse=srv_c1.adresse)
    s_, d_, brut_ = mm.jouer([{"op": "bg_verif", "dossier": mm.bg, "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"ligne": "", "config": True}
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    att = T_["bg_v_plusieurs"].replace("{0}", "a_base.json, b_base.json")
    cas.append((f"{lg} : plusieurs configurations de bases différentes : la ligne dit « {att} »", s_["ok"] and att in r_["ligne"] and r_["config"] is False and (".json " + T_["bg_v_config_ok"].replace("{0}", "").strip()) not in r_["ligne"] and r_["ligne"].startswith(att)
                and not appels_psql(mm) and not d_, r_["ligne"]))
    s_, d_, brut_ = mm.jouer([{"op": "bg_essai", "dossier": mm.bg, "coalition": "blue", "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": True, "Lignes": ["?"]}
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    attm = T_["bg_m_plusieurs"].replace("{0}", "a_base.json, b_base.json")
    cas.append((f"{lg} : « Essayer la lecture » : le texte de « plusieurs », aucun psql, rien d'écrit", s_["ok"] and not r_["Ok"] and r_["Lignes"] == [T_["bg_essai_echec"].replace("{0}", attm)] and not appels_psql(mm) and not d_, " ".join(r_["Lignes"])[:200]))
    # sept configurations en conflit : cinq noms au plus, puis « et 2 autres » / « and 2 more » (la ligne comme l'echec de « Essayer la lecture »)
    mdp7 = ["MdpEcarteN%d-000%d" % (i, i) for i in range(1, 8)]
    JETONS_A_CHERCHER.update(mdp7)
    sept = {"f%d.json" % i: conf_bg("postgres://u:%s@h:5432/b%d" % (mdp7[i - 1], i), ["X"]) for i in range(1, 8)}
    mm = monde_bg(lg, fichiers_bg=sept, adresse=srv_c1.adresse)
    s_, d_, brut_ = mm.jouer([{"op": "bg_verif", "dossier": mm.bg, "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"ligne": ""}
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    cinq = "f1.json, f2.json, f3.json, f4.json, f5.json " + T_["bg_noms_autres"].replace("{0}", "2")
    cas.append((f"{lg} : sept configurations en conflit : la ligne dit cinq noms puis « {T_['bg_noms_autres'].replace('{0}', '2')} »", s_["ok"] and T_["bg_v_plusieurs"].replace("{0}", cinq) in r_["ligne"] and "f6.json" not in r_["ligne"] and "f7.json" not in r_["ligne"], r_["ligne"]))
    s_, d_, brut_ = mm.jouer([{"op": "bg_essai", "dossier": mm.bg, "coalition": "blue", "instance": "DCS.server"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": True, "Lignes": ["?"]}
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    cas.append((f"{lg} : sept configurations en conflit : « Essayer la lecture » dit cinq noms puis « {T_['bg_noms_autres'].replace('{0}', '2')} », aucun psql",
                s_["ok"] and not r_["Ok"] and r_["Lignes"] == [T_["bg_essai_echec"].replace("{0}", T_["bg_m_plusieurs"].replace("{0}", cinq))] and not appels_psql(mm), " ".join(r_["Lignes"])[:200]))
    # le titre du dialogue de choix du dossier
    titre = T_["bg_parcourir_titre"]
    cas.append((f"{lg} : le titre du dialogue de choix du dossier parle de son fichier de configuration .json (plus de config.json)", ("celui de son fichier de configuration .json" in titre if lg == "fr" else "its .json configuration file" in titre) and "config.json" not in titre, titre))
cas.append(("l'ancien texte de « config.json introuvable / illisible » et de « database hors forme » n'existe plus (clés bg_v_config_absent, bg_v_config_illisible, bg_v_database_hors, bg_m_config, bg_m_database)",
            not any(k in d for d in (fr_, en_) for k in ("bg_v_config_absent", "bg_v_config_illisible", "bg_v_database_hors", "bg_m_config", "bg_m_database")), ""))
cas.append(("rien n'est parti vers la Ready Room, et aucun mot de passe (celui du fichier choisi ou ceux des fichiers écartés) ni adresse database dans aucune sortie", not srv_c1.recus and sans_mdp(*vus) and not any(m_ in v for v in vus for m_ in (MDP_E_A, MDP_E_B, *mdp7)), f"{len(srv_c1.recus)} requête(s)"))
TEXTE_VU.extend(vus)
srv_c1.arreter()
ajoute("calque : la configuration trouvée par son contenu (C1, C2)", "la ligne sous le champ commence par « <nom du fichier> trouvé » (DCSBattleground.json), puis la base sans mot de passe, le serveur DCS, psql ; avec plusieurs fichiers valides, le serveur DCS de cette installation choisit ; des bases différentes sans moyen de choisir : le texte « plusieurs configurations de Battleground pour des bases différentes : <noms> » (fr et en), sur la ligne comme en échec de « Essayer la lecture » ; « Essayer la lecture » lit avec ce fichier (même compte, un seul psql, le mot de passe du seul fichier choisi) ; le titre du dialogue dit « le dossier de Battleground (celui de son fichier de configuration .json) » ; aucun mot de passe, choisi ou écarté, dans aucune sortie",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2][:200]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- C4 : l'ecriture des reglages (le chemin de Save-ReglagesMaj), et leur reprise a l'installation
cas = []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    mm = monde_bg(lg, dossier=False, psql=False)
    avant_t = config_texte(mm)
    s_, d_, _ = mm.jouer([{"op": "bg_ecrire", "actif": True, "dossier": mm.bg, "coalition": "blue", "instance": "DCS.server"}, {"op": "bg_lire"}])
    r_ = s_["sorties"][0]["r"] if s_["ok"] else {"Ok": False, "Lignes": []}
    apres_t = config_texte(mm)
    j_av, j_ap = json.loads(avant_t), json.loads(apres_t)
    prefixe = avant_t[:avant_t.rindex("}")].rstrip()
    cas.append((f"{lg} : case cochée, dossier et coalition : écrits par insertion, le reste du texte n'est pas reformaté", s_["ok"] and r_["Ok"] and apres_t.startswith(prefixe) and apres_t.count('"bg_actif"') == 1
                and j_ap == {**j_av, "bg_actif": True, "bg_dossier": mm.bg, "bg_coalition": "blue"} and not os.path.exists(os.path.join(mm.paquet, "envoi", "readyroom_envoi.json.tmp"))
                and s_["sorties"][1]["r"] == {"Actif": True, "Dossier": mm.bg, "Coalition": "blue", "Psql": ""}, f"{r_['Lignes']}"))
    s2, d2, _ = mm.jouer([{"op": "bg_ecrire", "actif": False, "dossier": mm.bg, "coalition": "", "instance": "DCS.server"}])
    t2 = config_texte(mm)
    cas.append((f"{lg} : décochée : seule la valeur de bg_actif change (le dossier et la coalition restent)", s2["ok"] and t2 == apres_t.replace('"bg_actif": true', '"bg_actif": false'), f"{s2['sorties'][0]['r']['Lignes']}"))
    s3, d3, _ = mm.jouer([{"op": "bg_ecrire", "actif": True, "dossier": mm.bg, "coalition": "red", "instance": "DCS.server"}])
    t3 = config_texte(mm)
    cas.append((f"{lg} : la coalition change : rouge", s3["ok"] and json.loads(t3)["bg_coalition"] == "red" and json.loads(t3)["bg_actif"] is True, ""))
    # refus : rien n'est ecrit
    for nom, args in (("dossier relatif", {"actif": True, "dossier": "bg/dossier", "coalition": "blue"}), ("coalition inconnue", {"actif": True, "dossier": mm.bg, "coalition": "verte"})):
        avant_r = config_texte(mm)
        sr, dr, _ = mm.jouer([{"op": "bg_ecrire", **args, "instance": "DCS.server"}])
        rr = sr["sorties"][0]["r"] if sr["ok"] else {"Ok": True, "Lignes": ["?"]}
        cas.append((f"{lg} : refus « {nom} » : rien d'écrit", sr["ok"] and not rr["Ok"] and config_texte(mm) == avant_r and not dr and bool(rr["Lignes"]), f"{rr['Lignes']}"))
    # sans configuration, ou illisible : rien n'est ecrit
    for nom, contenu in (("sans configuration", None), ("configuration illisible", b"{pas du json")):
        mmx = monde_bg(lg, dossier=False, psql=False)
        pcfg = os.path.join(mmx.paquet, "envoi", "readyroom_envoi.json")
        if contenu is None:
            os.remove(pcfg)
        else:
            ecrire(pcfg, contenu)
        av = lire(pcfg) if os.path.exists(pcfg) else None
        sx, dx, _ = mmx.jouer([{"op": "bg_ecrire", "actif": True, "dossier": mmx.bg, "coalition": "blue", "instance": "DCS.server"}])
        rx = sx["sorties"][0]["r"] if sx["ok"] else {"Ok": True, "Lignes": ["?"]}
        cas.append((f"{lg} : {nom} : rien d'écrit", sx["ok"] and not rx["Ok"] and (lire(pcfg) if os.path.exists(pcfg) else None) == av and not dx, f"{rx['Lignes']}"))
    # une reinstallation garde les cles bg_* (New-TexteConfiguration)
    srv_i = serveur()
    mmi = monde_bg(lg, bg_actif=True, bg_coalition="red", adresse=srv_i.adresse, purge_jours=10)
    avant_i = json.loads(config_texte(mmi))
    si, di, _ = mmi.jouer([{"op": "installer", "instance": "DCS.server", "adresse": srv_i.adresse, "jeton": "", "agent": True, "envoi": True}])
    ri = si["sorties"][0]["r"] if si["ok"] else {"Ok": False, "Lignes": []}
    apres_i = json.loads(config_texte(mmi))
    cas.append((f"{lg} : une réinstallation garde bg_actif, bg_dossier, bg_coalition et bg_psql", si["ok"] and ri["Ok"] and all(apres_i.get(k) == avant_i.get(k) for k in ("bg_actif", "bg_dossier", "bg_coalition", "bg_psql"))
                and apres_i["bg_actif"] is True and apres_i["purge_jours"] == 10, f"{ {k: v for k, v in apres_i.items() if k.startswith('bg_')} } {ri['Lignes'][:2]}"))
    srv_i.arreter()
    # une configuration sans cles bg_* ne gagne aucune cle bg_* a la reinstallation (la forme d'avant est gardee)
    srv_i = serveur()
    mmj = monde_bg(lg, dossier=False, psql=False, adresse=srv_i.adresse)
    sj, dj, _ = mmj.jouer([{"op": "installer", "instance": "DCS.server", "adresse": srv_i.adresse, "jeton": "", "agent": True, "envoi": True}])
    cas.append((f"{lg} : une configuration sans clés du calque n'en gagne pas à la réinstallation", sj["ok"] and not any(k.startswith("bg_") for k in json.loads(config_texte(mmj))), ""))
    srv_i.arreter()
ajoute("calque : écriture des réglages (C4)", "case, dossier et coalition s'écrivent dans readyroom_envoi.json par le chemin de Save-ReglagesMaj : insertion ou remplacement de la valeur (le reste du texte n'est pas reformaté), fichier à côté validé par Get-ConfigurationEnvoi, relu, remplacé ; un dossier relatif ou une coalition inconnue sont refusés, sans configuration lisible rien n'est écrit ; une réinstallation garde bg_actif, bg_dossier, bg_coalition et bg_psql, et n'en ajoute pas à une configuration qui n'en avait pas ; fr et en",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2][:200]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- C1 : le cadre, grisé tant que la case est décochée ; aucune coalition choisie au départ (les vraies fonctions de la fenêtre, sur des contrôles factices)
cas, vus = [], []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    srv_f = serveur()
    mm = monde_bg(lg, dossier=False, psql=True, adresse=srv_f.adresse)
    pcfg = os.path.join(mm.paquet, "envoi", "readyroom_envoi.json")
    etapes = [{"a": "ouvrir"}, {"a": "bg_case", "coche": True}, {"a": "bg_coalition", "coalition": "red"}, {"a": "bg_coalition", "coalition": "blue"}, {"a": "bg_dossier", "texte": mm.bg},
              {"a": "bg_essayer"}, {"a": "bg_dossier", "texte": "dossier/relatif"}, {"a": "bg_case", "coche": False}, {"a": "actualiser"}, {"a": "bg_case", "coche": True}, {"a": "actualiser"}]
    s_, d_, brut_ = mm.jouer([{"op": "fenetre", "jeton": JETON, "etapes": etapes, "instance": "DCS.server"}])
    fen = s_["sorties"][0]["r"] if s_["ok"] else {"observations": [{}] * len(etapes)}
    o = fen["observations"]
    vus.append(brut_ + json.dumps(s_, ensure_ascii=False))
    cfgs = json.loads(config_texte(mm))
    cas.append((f"{lg} : à l'ouverture : case décochée, champ, « Parcourir… », choix et « Essayer la lecture » grisés, aucune coalition choisie, ligne « aucun dossier »",
                s_["ok"] and o[0].get("bg_case") is False and o[0].get("bg_champ_actif") is False and o[0].get("bg_parcourir_actif") is False and o[0].get("bg_radios_actifs") is False
                and o[0].get("bg_essayer_actif") is False and o[0].get("bg_bleue") is False and o[0].get("bg_rouge") is False and o[0].get("bg_verif") == T_["bg_v_aucun"],
                f"{ {k: v for k, v in (o[0] if o else {}).items() if k.startswith('bg_')} }"))
    cas.append((f"{lg} : la case cochée dégrise tout, et s'écrit (bg_actif) ; toujours aucune coalition", o[1].get("bg_case") is True and o[1].get("bg_champ_actif") is True and o[1].get("bg_parcourir_actif") is True
                and o[1].get("bg_radios_actifs") is True and o[1].get("bg_essayer_actif") is True and o[1].get("bg_bleue") is False and o[1].get("bg_rouge") is False
                and T_["bg_reglages_ok"].replace("{0}", T_["oui"]).split(" {1}")[0] in o[1].get("resultat", ""), f"{o[1].get('resultat', '')[:120]}"))
    cas.append((f"{lg} : le choix de la coalition : un seul à la fois, écrit (rouge, puis bleue)", o[2].get("bg_rouge") is True and o[2].get("bg_bleue") is False and o[3].get("bg_bleue") is True and o[3].get("bg_rouge") is False and cfgs.get("bg_coalition") == "blue", f"{cfgs.get('bg_coalition')}"))
    cas.append((f"{lg} : le dossier choisi s'écrit et la ligne de vérification suit (config.json, base sans mot de passe, serveur DCS, psql)",
                cfgs.get("bg_dossier") != "dossier/relatif" and o[4].get("bg_dossier") == mm.bg and T_["bg_v_config_ok"].replace("{0}", "config.json") in o[4].get("bg_verif", "") and "%s@127.0.0.1:5432/%s" % (pg_banc.COMPTE, pg_banc.BASE) in o[4].get("bg_verif", "")
                and T_["bg_v_serveur_ok"].replace("{0}", SERV) in o[4].get("bg_verif", "") and T_["bg_v_psql_ok"] in o[4].get("bg_verif", ""), f"{o[4].get('bg_verif', '')[:200]}"))
    cas.append((f"{lg} : « Essayer la lecture » : le compte dans le résultat, rien n'est parti", phrase_essai(T_, NB_BLEU, "blue", IGN_BLEU) == o[5].get("resultat") and not srv_f.recus, f"{o[5].get('resultat', '')[:120]} ; {len(srv_f.recus)} requête(s)"))
    cas.append((f"{lg} : un dossier relatif est refusé (message), la valeur écrite revient dans le champ", o[6].get("resultat") == T_["bg_reglages_relatif"] and o[6].get("bg_dossier") == mm.bg, f"{o[6].get('resultat', '')[:100]} ; {o[6].get('bg_dossier')}"))
    cas.append((f"{lg} : décochée, tout se grise de nouveau et la valeur écrite reste (relue à l'actualisation) ; recochée : dégrisé", o[7].get("bg_champ_actif") is False and o[7].get("bg_essayer_actif") is False and o[8].get("bg_case") is False and o[8].get("bg_dossier") == mm.bg
                and o[8].get("bg_champ_actif") is False and o[9].get("bg_champ_actif") is True and o[10].get("bg_case") is True and o[10].get("bg_bleue") is True and o[10].get("bg_champ_actif") is True, ""))
    cas.append((f"{lg} : le mot de passe n'est nulle part dans ce que la fenêtre montre", sans_mdp(json.dumps(o, ensure_ascii=False), brut_), ""))
    srv_f.arreter()
# le code : les controles, les textes et la mise en page (le rendu se juge sous Windows)
src_n = tout["noyau.ps1"]
cas.append(("code : le cadre est sous la rangée de la mise à jour ; case décochée, aucun choix de coalition, Parcourir par FolderBrowserDialog, bouton Essayer la lecture", all(x in src_a for x in (
    "$script:CaseBg.Checked = $false", "$script:RadioBgBleue.Checked = $false", "$script:RadioBgRouge.Checked = $false", "FolderBrowserDialog", "New-BoutonSimple $script:CadreBg", "'bg_essayer'", "'bg_parcourir'",
    "Set-CleTexte $script:CaseBg 'bg_case'", "Set-CleTexte $script:RadioBgBleue 'bg_bleue'", "Set-CleTexte $script:RadioBgRouge 'bg_rouge'", "$script:CadreBg.Location = New-Object System.Drawing.Point(16, 734)")), ""))
cas.append(("code : les boutons d'action, le résultat et le pied descendent d'un bloc de 140 px, sans que rien d'autre ne bouge ni ne rétrécisse (rangée de la mise à jour 614 à 698 : la liste à 614, la case du pilotage du serveur à 644 (1.9.0), celle de l'arrêt de la machine à 666 (1.14.0), les boutons 692 ; cadre 734, boutons 872, résultat 916 et 940 de 104 de haut, pied 1056)",
            all(x in src_a for x in ("New-Object System.Drawing.Point(16, 872)", "New-Etiquette '' 16 916 400 22", "New-Object System.Drawing.Point(16, 940)", "New-Object System.Drawing.Size(768, 104)", "New-Object System.Drawing.Point(0, 1056)",
                                     "New-Object System.Drawing.Point(190, 614)", "New-Object System.Drawing.Point(16, 692)", "New-Etiquette '' 400 700 200 16", "New-Object System.Drawing.Size(768, 306)", "New-Object System.Drawing.Point(16, 160)")), ""))
cas.append(("code : la fenêtre ne dépasse pas l'écran (elle défile, AutoScroll) : Get-TailleClient", "AutoScroll = $true" in src_a and "Get-TailleClient -Contenu (1056 + $pied)" in src_a and "WorkingArea" in F.get("Get-TailleClient", ""), ""))
cas.append(("code : « Essayer la lecture » n'envoie jamais (ni Send-Calque, ni Invoke-Calque) et ne garde ni le JSON ni la sortie de psql", "Send-Calque" not in src_a + src_n and "Invoke-Calque" not in src_a + src_n
            and "$lec.Json" not in src_n and "WriteAllText" not in ASTS["noyau.ps1"]["textes"].get("Invoke-EssaiLectureBg", ""), ""))
cles_bg = sorted(set(re.findall(r"'(bg_[a-z_]+)'", src_a + src_n)) - {"bg_actif", "bg_dossier", "bg_coalition", "bg_psql"})
absentes_bg = [k for k in cles_bg if k not in fr_ or k not in en_]
cas.append((f"textes : les {len(cles_bg)} clés « bg_ » utilisées existent en français et en anglais, avec les mêmes marques", not absentes_bg and len(cles_bg) > 30 and all(sorted(re.findall(r"\{\d\}", fr_[k])) == sorted(re.findall(r"\{\d\}", en_[k])) for k in cles_bg if k in fr_ and k in en_), f"absentes : {absentes_bg}"))
TEXTE_VU.extend(vus)
ajoute("calque : le cadre de l'assistant (C1)", "le cadre « Dessins de Battleground » sous la rangée de la mise à jour : la case « Envoyer les dessins de Battleground à la Ready Room » (décochée), le champ du dossier avec « Parcourir… », le choix « Bleue » / « Rouge » sans aucun choisi au départ, « Essayer la lecture » ; champ, choix et bouton grisés tant que la case est décochée ; case, coalition et dossier s'écrivent à chaque geste, la ligne de vérification suit le dossier ; les boutons d'action, le résultat et le pied descendent d'un bloc, aucun autre contrôle ne bouge ni ne rétrécit ; fr et en",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2][:200]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ---- le module du calque absent ou cassé : l'assistant s'ouvre, le cadre est grisé avec la mention
cas = []
for lg in ("fr", "en"):
    T_ = fr_ if lg == "fr" else en_
    for nom, casse in (("absent", None), ("illisible", b"function Get-CalqueLecture { ((( \n")):
        srv_f = serveur()
        mm = monde_bg(lg, dossier=True, psql=True, adresse=srv_f.adresse, bg_actif=True, bg_coalition="blue")
        mod = os.path.join(mm.paquet, "envoi", "readyroom_calque.ps1")
        if casse is None:
            os.remove(mod)
        else:
            ecrire(mod, casse)
        etapes = [{"a": "ouvrir"}, {"a": "actualiser"}, {"a": "bg_essayer"}]
        s_, d_, brut_ = mm.jouer([{"op": "fenetre", "jeton": JETON, "etapes": etapes, "instance": "DCS.server"}])
        fen = s_["sorties"][0]["r"] if s_["ok"] else {"observations": [{}] * len(etapes)}
        o = fen["observations"]
        cas.append((f"{lg} : module {nom} : la fenêtre s'ouvre, case, champ, Parcourir, choix et Essayer grisés, mention « {T_['bg_module_absent']} »",
                    s_["ok"] and all(o[i].get("bg_case_actif") is False and o[i].get("bg_champ_actif") is False and o[i].get("bg_parcourir_actif") is False and o[i].get("bg_radios_actifs") is False
                                     and o[i].get("bg_essayer_actif") is False and o[i].get("bg_verif") == T_["bg_module_absent"] for i in (0, 1)) and not appels_psql(mm),
                    f"{ {k: v for k, v in (o[1] if len(o) > 1 else {}).items() if k.startswith('bg_')} }"))
        srv_f.arreter()
cas.append(("la ligne de la mention existe en français et en anglais", fr_.get("bg_module_absent") == "module du calque absent" and en_.get("bg_module_absent", "").strip() != "", ""))
cas.append(("le chargement du module est dans un try, celui de la mise à jour reste nu", "readyroom_calque.ps1'))\n    if" in src_n and "$script:ModuleCalque = $false\ntry {" in src_n
            and re.search(r"(?m)^\. \(\[System\.IO\.Path\]::Combine\(\$PSScriptRoot, '\.\.', 'envoi', 'readyroom_maj\.ps1'\)\)$", src_n) is not None, ""))
ajoute("calque : l'assistant sans le module", "le module readyroom_calque.ps1 absent ou cassé (fr et en) : l'assistant s'ouvre quand même, tout le cadre « Dessins de Battleground » est grisé (case comprise) avec la mention « module du calque absent » ; aucun appel à psql ; le chargement de readyroom_maj.ps1 n'est pas touché",
       f"{sum(1 for c in cas if c[1])}/{len(cas)} cas ; écarts : {[(c[0], c[2][:200]) for c in cas if not c[1]] or 'aucun'}", all(c[1] for c in cas))

# ================================================================== la porte « ce qu'il touche », complétée
tout_texte = "\n".join(TEXTE_VU)
jetons = {JETON, *JETONS_A_CHERCHER}
fuite = sorted(j for j in jetons if j in tout_texte)
for i, (p_, a_, m_, v_) in enumerate(lignes):
    if p_ == "ce qu'il touche":
        ok_t = not VIOLATIONS and not REQUETES_MAUVAISES and NB_RUNS[0] > 20 and not fuite
        lignes[i] = (p_, a_, f"{NB_RUNS[0]} passes ; écarts au §3.11 : {VIOLATIONS[:5] or 'aucun'} ; requêtes autres que la sonde : {REQUETES_MAUVAISES[:5] or 'aucune'} ; "
                     f"jetons ({len(jetons)}) retrouvés dans une sortie : {fuite or 'nulle part'}", "OK" if ok_t else "ECART")

# ================================================================== sortie
for d in TMPS:
    shutil.rmtree(d, ignore_errors=True)
ORDRE = ["syntaxe", "5.1", "encodage", "textes", "instances", "saved games", "agent", "adresse", "installer", "installer : garder", "installer : refus", "installer : autre dossier",
         "sonde", "tâche", "envois", "extinction", "passe", "désinstaller", "diagnostic", "diagnostic : identique à la base", "diagnostic : horloge", "crédit", "design : clés de textes", "design : adresses des liens", "design : rien d'encodé",
         "design : marque", "design : langue choisie", "design : fenêtre", "design : boutons et crédit", "ce qu'il touche", "interdits", "presse-papiers", "intouchables"]
ordre_init = [x[0] for x in lignes]
lignes.sort(key=lambda l: (ORDRE.index(l[0]) if l[0] in ORDRE else 100 + ordre_init.index(l[0])))
sortie = ["| porte | attendu | mesure | verdict |", "|---|---|---|---|"]
for p_, a_, m_, v_ in lignes:
    sortie.append(f"| {p_} | {a_} | {m_} | {v_} |")
print("\n".join(sortie))
nb = sum(1 for l in lignes if l[3] != "OK")
print(f"\n{len(lignes) - nb} porte(s) OK, {nb} ecart(s).")
sys.exit(1 if nb else 0)
