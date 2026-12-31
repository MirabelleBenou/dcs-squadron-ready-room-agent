#!/usr/bin/env python3
"""Banc du pilotage des missions cote agent (1.11.0, pause automatique 1.12.0, depot et suppression de missions 1.13.0) : le vrai script d'envoi contre le faux serveur, et le vrai hook (lua5.1, DCS de doublures,
temps reel : banc/pilotage_reel.lua) de l'autre cote du dossier commande. Les durees sont ramenees a quelques secondes dans les copies des modules.

Usage : python3 -B portes_pilotage.py          (PWSH = chemin de pwsh, par defaut `pwsh` ; lua5.1 dans le PATH)
Code de sortie : 1 s'il reste au moins un ecart.
"""
import datetime
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile

ici = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ici)
from faux_serveur import FauxServeur  # noqa: E402
from fixtures_maj import (module_banc, fichiers_release, lire, ecrire)  # noqa: E402

RACINE = os.environ.get("AGENT_RACINE") or os.path.dirname(os.path.dirname(ici))
ENVOI = os.path.join(RACINE, "envoi")
BANC = os.path.join(RACINE, "banc")
PWSH = os.environ.get("PWSH") or "pwsh"
JETON = "JETON-PILOTAGE-BANC-0123456789"
MISSIONS = "/api/agent/missions"
NOUVELLE = json.loads(lire(os.path.join(RACINE, "maj.json"), "r"))["version"]
_vues = re.findall(r"(?m)^## (RRA-V\d+\.\d+\.\d+)", lire(os.path.join(RACINE, "CHANGELOG.md"), "r"))
INSTALLEE = _vues[_vues.index(NOUVELLE) + 1] if NOUVELLE in _vues else _vues[0]
TYPES_HOOK = "mission-charger,mission-relancer,mission-pause,mission-reprendre,mission-arreter,mission-annuler,pause-auto"
TYPES_MISSION = TYPES_HOOK + ",mission-deposer,mission-supprimer"
CANAL = {"FinS": 12, "ReseauFinS": 14, "GetMinS": 2, "PostFinS": 16, "PostMinS": 1, "RrlogMaxS": 6, "RrlogEnvoiS": 7, "MajMaxS": 5, "DelaiGetS": 8, "DelaiPostS": 2,
         "RepliS": 2, "RapideS": 1}
PILOTE = {"PriseS": 6, "ChargementS": 8, "DelaiPostS": 2, "DelaiCedeS": 1, "ListeRepriseS": 2}
DEPOT = {"ResteMinS": 2, "SansOctetS": 3}

lignes = []
TMPS, SERVEURS, PROCS, JOURNAUX = [], [], [], []


def ajoute(porte, attendu, mesure, ok):
    lignes.append((porte, attendu, str(mesure).replace("|", "/"), "OK" if ok else "ECART"))
    print("  %s %s" % ("ok " if ok else "ECART", porte), flush=True)


def iso(decalage_s=0.0):
    d = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=decalage_s)
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def reduit(nom, prefixe, reglages):
    t = lire(os.path.join(ENVOI, nom), "r")
    for cle, val in reglages.items():
        t, n = re.subn(r"(?m)^\$script:%s%s = -?[0-9.]+" % (prefixe, cle), lambda m, cle=cle, val=val: "$script:%s%s = %s" % (prefixe, cle, val), t)
        assert n == 1, cle
    return t.encode("ascii")


def attendre(cond, delai=20.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if cond():
            return True
        time.sleep(0.05)
    return False


class Monde:
    def __init__(self, instances=("DCS.a",), case=True, canal=None, pilote=None, cfg=None, depot=None, doublure=""):
        self.srv = FauxServeur(jeton=JETON)
        self.srv.demarrer()
        SERVEURS.append(self.srv)
        self.racine = tempfile.mkdtemp(prefix="rrpil_")
        TMPS.append(self.racine)
        self.paquet = os.path.join(self.racine, "paquet pilotage")
        self.saved = os.path.join(self.racine, "saved")
        self.home = os.path.join(self.racine, "home")
        os.makedirs(os.path.join(self.home, "tmp"))
        fichiers = fichiers_release(INSTALLEE, self.srv.port, marque="installee", noyau_v=INSTALLEE[len("RRA-V"):])
        fichiers["envoi/readyroom_maj.ps1"] = module_banc(self.srv.port, "https", ("127.0.0.1",), 2, None, "")
        fichiers["envoi/readyroom_envoi.ps1"] = lire(os.path.join(ENVOI, "readyroom_envoi.ps1"))
        fichiers["envoi/readyroom_ordres.ps1"] = reduit("readyroom_ordres.ps1", "Ordres", dict(CANAL, **(canal or {})))
        fichiers["envoi/readyroom_pilotage.ps1"] = reduit("readyroom_pilotage.ps1", "Pil", dict(PILOTE, **(pilote or {})))
        fichiers["envoi/readyroom_depot.ps1"] = reduit("readyroom_depot.ps1", "Dep", dict(DEPOT, **(depot or {}))) + doublure.encode("ascii")
        for rel, o in fichiers.items():
            ecrire(os.path.join(self.paquet, rel), o)
        self.dir_envoi = os.path.join(self.paquet, "envoi")
        self.verrous = {}
        self.hooks = {}
        for nom in instances:
            d = os.path.join(self.saved, nom)
            ecrire(os.path.join(d, "Scripts", "Hooks", "readyroom_agent.lua"), lire(os.path.join(RACINE, "readyroom_agent.lua")))
            ecrire(os.path.join(d, "Logs", "dcs.log"), b"log\n")
            os.makedirs(os.path.join(d, "Logs", "ReadyRoom"), exist_ok=True)
        c = {"adresse": self.srv.adresse, "jeton": JETON, "dossier": os.path.join(self.saved, instances[0], "Logs", "ReadyRoom"), "saved_games": self.saved}
        if case is not None:
            c["pilotage_serveur"] = case
        c.update(cfg or {})
        self.cfg = c
        self.ecrire_cfg()
        ecrire(os.path.join(self.paquet, "maj", "etat.json"), json.dumps({"etat": "a-jour", "code": "", "detail": "", "heure": iso(), "dernier_appel": iso(-120), "appel": "ok",
                                                                             "designee_version": "", "designee_sha256": "", "designee_mode": "", "designee_maintenant": False,
                                                                             "chargeur_en_attente": False, "heure_install": ""}).encode())

    def ecrire_cfg(self):
        ecrire(os.path.join(self.dir_envoi, "readyroom_envoi.json"), json.dumps(self.cfg).encode())

    def chemin(self, inst, *p):
        return os.path.join(self.saved, inst, *p)

    def cmd(self, inst, *p):
        return os.path.join(self.saved, inst, "Logs", "ReadyRoom", "commande", *p)

    def tenir(self, inst="DCS.a"):
        f = open(self.chemin(inst, "Logs", "dcs.log"), "ab")
        fcntl.flock(f, fcntl.LOCK_EX)
        self.verrous[inst] = f

    def lacher(self, inst="DCS.a"):
        self.verrous.pop(inst).close()

    def dcs(self, inst="DCS.a", joueurs=0):
        """DCS tourne : dcs.log tenu, et le vrai hook en temps reel ; attend son premier signe de vie."""
        os.makedirs(self.cmd(inst), exist_ok=True)
        self.tenir(inst)
        ecrire(self.chemin(inst, "banc.txt"), ("joueurs %d" % joueurs).encode())
        p = subprocess.Popen(["lua5.1", os.path.join(BANC, "pilotage_reel.lua"), os.path.join(RACINE, "readyroom_agent.lua"), self.chemin(inst)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        PROCS.append(p)
        self.hooks[inst] = p
        assert attendre(lambda: os.path.exists(self.cmd(inst, "vie.txt"))), "le hook ne demarre pas"

    def arreter_dcs(self, inst="DCS.a"):
        p = self.hooks.pop(inst)
        p.kill()
        p.wait()
        self.lacher(inst)
        f = self.chemin(inst, "Logs", "ReadyRoom", "etat", "etat.txt")
        if os.path.exists(f):
            os.remove(f)

    def vie(self, inst="DCS.a", age=0, version=None):
        os.makedirs(self.cmd(inst), exist_ok=True)
        ecrire(self.cmd(inst, "vie.txt"), ("RRVIE\t1\t%s\t%s\tfin\n" % (iso(-age), version or NOUVELLE[5:])).encode())

    def env(self):
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.home, "TMPDIR": os.path.join(self.home, "tmp"),
                "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "LANG": "C.UTF-8"}

    def commande(self, mode=None):
        c = [PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(self.dir_envoi, "readyroom_envoi.ps1")]
        return c + (["-Mode", mode] if mode else [])

    def lancer(self, mode=None):
        p = subprocess.run(self.commande(mode), cwd=self.racine, env=self.env(), capture_output=True, timeout=120)
        self.sortie, self.rc = (p.stdout + p.stderr).decode("utf-8", "replace"), p.returncode
        return p.returncode

    def lancer_async(self):
        p = subprocess.Popen(self.commande(), cwd=self.racine, env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        PROCS.append(p)
        return p

    def finir(self, p):
        out, _ = p.communicate(timeout=120)
        self.sortie, self.rc = out.decode("utf-8", "replace"), p.returncode
        JOURNAUX.append(self.journal() + "\n" + self.sortie)
        return p.returncode

    def journal(self):
        p = os.path.join(self.dir_envoi, "readyroom_envoi.log")
        return open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""

    # ---- ce que la Ready Room a recu
    def etats(self):
        return [r["json"] for r in self.srv.requetes("POST", "/api/agent/etat") if r.get("json")]

    def instance_etat(self, inst="DCS.a"):
        e = self.etats()
        return {i["cle"]: i for i in e[-1]["instances"]}[inst] if e else None

    def resultats(self, ident=None):
        r = [(i, j.get("statut"), j.get("detail")) for i, j in self.srv.resultats() if j.get("statut") != "en-cours"]
        return [x for x in r if ident is None or x[0] == ident]

    def en_cours(self, ident):
        return [j.get("detail") for i, j in self.srv.resultats() if i == ident and j.get("statut") == "en-cours"]

    def requete_de(self, ident):
        return [r for r in self.srv.recus if r["methode"] == "POST" and r["chemin"] == "/api/agent/ordres/" + ident and r["json"]["statut"] != "en-cours"]

    def ordre(self, ident, genre, inst="DCS.a", attendue="Alpha", depuis=None, **kw):
        """Un ordre comme l'App le pose : attendue et attendue_depuis sont ceux de l'etat que l'agent a envoye."""
        o = {"id": ident, "type": genre, "emis": iso(), "instance": inst, "attendue": attendue, "attendue_depuis": depuis, "preavis_s": 0, "preavis_texte": ""}
        o.update(kw)
        return o

    def depuis(self, inst="DCS.a"):
        """Le depuis de la mission en cours, lu dans etat.txt une fois l'agent venu creer son dossier."""
        f = self.chemin(inst, "Logs", "ReadyRoom", "etat", "etat.txt")
        os.makedirs(os.path.dirname(f), exist_ok=True)
        assert attendre(lambda: os.path.exists(f) and len(open(f, encoding="utf-8").read().split("\t")) == 8), "pas d'etat.txt"
        return open(f, encoding="utf-8").read().split("\t")[4]

    def arreter(self):
        for p in list(self.hooks.values()):
            p.kill()
            p.wait()
        self.hooks = {}
        self.srv.arreter()


def nettoyer():
    for p in PROCS:
        if p.poll() is None:
            p.kill()
            p.wait()
    for s in SERVEURS:
        s.arreter()
    for d in TMPS:
        shutil.rmtree(d, ignore_errors=True)


def porte_module():
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(ici, "analyse_ast.ps1"), os.path.join(ENVOI, "readyroom_pilotage.ps1")], capture_output=True, timeout=120)
    A = json.loads(r.stdout.decode("utf-8"))
    T = lire(os.path.join(ENVOI, "readyroom_pilotage.ps1"))
    ps7 = {"TernaryExpressionAst", "PipelineChainAst", "NullConditionalMemberAccessAst", "NullConditionalIndexExpressionAst", "QuestionQuestion", "QuestionDot", "AndAnd", "OrOr", "Question"}
    mauvais = sorted(ps7 & (set(A["types"]) | set(A["jetons"])))
    if A["erreurs"]:
        mauvais.append("erreurs d'analyse")
    if not all(b < 128 for b in T) or T.startswith(b"\xef\xbb\xbf") or b"\r" in T:
        mauvais.append("ASCII, BOM ou CR")
    for rx in (r"SendAsync", r"HttpClient", r"Invoke-WebRequest", r"Invoke-RestMethod", r"Invoke-Expression", r"Start-Process", r"Remove-Item", r"Set-Content", r"Add-Content", r"Out-File", r"\$IsLinux", r"\$IsWindows"):
        if re.search(rx, T.decode("utf-8", "replace")):
            mauvais.append(rx)
    ajoute("pilotage : module a part, 5.1, un seul code reseau", "sans erreur d'analyse, ASCII sans BOM, rien de propre a PowerShell 7, aucun code reseau a lui", mauvais or "aucun ecart", not mauvais)


def porte_nominale():
    m = Monde()
    m.dcs()
    m.srv.poser_ordres({"statut": 204, "retard": 0.5})
    p = m.lancer_async()
    d = m.depuis()
    m.srv.poser_ordres({"ordres": [m.ordre("o-pause", "mission-pause", depuis=d)]}, {"statut": 204, "retard": 6})
    ok_r = attendre(lambda: m.resultats("o-pause"), 20)
    m.finir(p)
    g = m.srv.requetes("GET", "/api/agent/ordres")
    h = g[0]["entetes"]
    ajoute("pilotage : case cochee, les types annonces", "les six types de mission, pause-auto, mission-deposer et mission-supprimer a la suite des quatre, X-RR-Agent-Pilotage-Serveur 1",
           h.get("X-RR-Agent-Ordres"), h.get("X-RR-Agent-Ordres") == "rrlog,agent-maj,agent-version,diagnostic," + TYPES_MISSION and h.get("X-RR-Agent-Pilotage-Serveur") == "1")
    i = m.instance_etat()
    ajoute("pilotage : pilotable dans l'etat (L6)", "true : case cochee et vie.txt recent", i, i is not None and i.get("pilotable") is True and i["etat"] in ("en-cours", "en-pause"))
    listes = [r["json"] for r in m.srv.requetes("POST", MISSIONS)]
    une = listes[0] if listes else {}
    noms = [x["nom"] for x in une.get("missions", [])]
    ok = (bool(listes) and une.get("format") == 1 and une.get("instance") == "DCS.a" and une.get("tronquee") is False and noms == ["Alpha", "Bravo \u00c9t\u00e9", "Charlie"]
          and une.get("en_cours") == une["missions"][0]["id"] and all(re.fullmatch(r"[A-Za-z0-9-]{1,64}", x["id"]) for x in une["missions"])
          and m.racine not in json.dumps(listes) and len(listes) == 1)
    ajoute("pilotage : la liste des missions (L7)", "un POST au depart, instance, en_cours, noms sans chemin ; inchangee : pas de second envoi", f"{len(listes)} envoi(s) ; {noms}", ok)
    r = m.requete_de("o-pause")
    tenus = [(a["t"], b["t"]) for a, b in zip(g, g[1:]) if r and b["t"] - a["t"] > 5.5 and a["t"] < r[0]["t"] < a["t"] + 6]
    ecart = (r[0]["t"] - tenus[0][0]) if tenus else None
    ajoute("pilotage : un resultat pendant un GET (L4)", "« fait », « en pause », poste a cote du GET en attente (moins de 4,5 s apres la remise, le temps de la prise et de la relecture du hook compris), sans le couper",
           f"{m.resultats()} ; {ecart} s apres la remise ; GET {len(g)}", ok_r and m.resultats("o-pause") == [("o-pause", "fait", "en pause")] and ecart is not None and ecart < 4.5)
    ajoute("pilotage : le journal", "depose puis fait ; ni chemin, ni nom de mission, ni jeton", [l for l in m.journal().splitlines() if "o-pause" in l][:3],
           "o-pause mission-pause : depose" in m.journal() and "o-pause mission-pause : fait" in m.journal() and JETON not in m.journal() and "Alpha" not in m.journal() and m.saved not in m.journal())
    m.arreter()


def porte_get_long():
    m = Monde(canal={"FinS": 30, "ReseauFinS": 34, "PostFinS": 36, "DelaiGetS": 25, "MajMaxS": 20})
    m.dcs()
    m.srv.poser_ordres({"statut": 204, "retard": 0.5})
    p = m.lancer_async()
    d = m.depuis()
    m.srv.poser_ordres({"ordres": [m.ordre("o-long", "mission-pause", depuis=d)]}, {"statut": 204, "retard": 18})
    m.finir(p)
    g = m.srv.requetes("GET", "/api/agent/ordres")
    r = m.requete_de("o-long")
    ecart = (r[0]["t"] - g[1]["t"]) if r and len(g) > 1 else None
    reprise = (g[3]["t"] - g[2]["t"]) if len(g) > 3 else None
    ajoute("pilotage : resultat pendant un GET de 18 s (L4)", "poste en 4,5 s au plus apres la remise (2 s au plus apres que le hook l'a ecrit), le GET de 18 s va a son terme",
           f"{ecart} s ; GET suivant {reprise} s apres", ecart is not None and ecart < 4.5 and reprise is not None and reprise > 17.5 and "aucune reponse" not in m.journal())
    m.arreter()


def porte_deux_passages():
    m = Monde(canal={"FinS": 10, "ReseauFinS": 12, "PostFinS": 14, "DelaiGetS": 3, "MajMaxS": 3})       # le canal dure assez pour voir la prise, pas le preavis entier
    m.dcs(joueurs=2)
    m.srv.poser_ordres({"statut": 204, "retard": 0.5})
    p = m.lancer_async()
    d = m.depuis()
    m.srv.poser_ordres({"ordres": [m.ordre("o-prev", "mission-relancer", depuis=d, preavis_s=25, preavis_texte="Relance \"x\" ]====]")]})
    m.finir(p)
    avant = m.resultats("o-prev")
    pris = os.path.exists(m.cmd("DCS.a", "pris.txt"))
    time.sleep(20)
    m.lancer()
    ajoute("pilotage : un ordre a cheval sur deux passages (L5)", "« en-cours » « preavis » au premier passage, pris.txt reste ; le suivant reprend la main et rend « fait » une fois ; « chargement » n'a pas a etre dit",
           f"avant {avant} ; pris {pris} ; en-cours {m.en_cours('o-prev')} ; {m.resultats('o-prev')}",
           not avant and pris and m.en_cours("o-prev")[:1] == ["pr\u00e9avis"] and m.resultats("o-prev") == [("o-prev", "fait", "mission relanc\u00e9e")])
    m.lancer()
    ajoute("pilotage : un resultat se rend une fois", "un passage de plus : aucun POST de plus pour cet ordre", m.resultats("o-prev"), len(m.resultats("o-prev")) == 1)
    m.srv.poser_ordres({"ordres": [m.ordre("o-prev", "mission-relancer", depuis=d)]})
    m.lancer()
    ajoute("pilotage : un ordre remis une seconde fois", "ni rejoue, ni refuse", f"{m.resultats('o-prev')} ; ordre.txt {os.path.exists(m.cmd('DCS.a', 'ordre.txt'))}",
           len(m.resultats("o-prev")) == 1 and "o-prev : deja depose" in m.journal() and not os.path.exists(m.cmd("DCS.a", "ordre.txt")))
    m.arreter()


def porte_cession():
    m = Monde(canal={"FinS": 40, "ReseauFinS": 45, "PostFinS": 50, "DelaiGetS": 20, "MajMaxS": 20})
    m.dcs(joueurs=1)
    m.srv.poser_ordres({"statut": 204, "retard": 0.5})
    m.srv.regler_ordres(statut=204, retard=15)
    p = m.lancer_async()
    d = m.depuis()
    m.srv.poser_ordres({"ordres": [m.ordre("o-cede", "mission-pause", depuis=d, preavis_s=15)]})
    assert attendre(lambda: m.en_cours("o-cede"), 25)
    t0 = time.monotonic()
    rc = m.lancer("extinction")
    duree = time.monotonic() - t0
    m.finir(p)
    pris = os.path.exists(m.cmd("DCS.a", "pris.txt"))
    ajoute("pilotage : cession pendant un preavis", "le canal cede a la passe d'extinction, qui obtient le verrou ; l'ordre continue dans les fichiers",
           f"extinction rc {rc} en {duree:.1f} s ; pris.txt {pris} ; (cede) {'(cede)' in m.journal()}", rc == 0 and duree < 15 and pris and "(cede)" in m.journal() and not m.resultats("o-cede"))
    time.sleep(12)
    m.srv.regler_ordres()
    m.lancer()
    ajoute("pilotage : puis le passage suivant rend le resultat", "« fait », « en pause »", m.resultats("o-cede"), m.resultats("o-cede") == [("o-cede", "fait", "en pause")])
    m.arreter()


def porte_deux_instances_et_annulation():
    m = Monde(instances=("DCS.a", "DCS.b"), canal={"FinS": 20, "ReseauFinS": 24, "PostFinS": 26, "DelaiGetS": 5, "MajMaxS": 15})
    m.dcs("DCS.a", joueurs=1)
    m.dcs("DCS.b", joueurs=1)
    m.srv.poser_ordres({"statut": 204, "retard": 0.5})
    p = m.lancer_async()
    da, db = m.depuis("DCS.a"), m.depuis("DCS.b")
    # deux instances, un preavis chacune ; puis un second ordre sur l'une (refuse), une annulation d'un autre id, et l'annulation de l'autre
    m.srv.poser_ordres({"ordres": [m.ordre("a1", "mission-pause", "DCS.a", depuis=da, preavis_s=9), m.ordre("b1", "mission-relancer", "DCS.b", depuis=db, preavis_s=20)]},
                       {"retard": 2, "ordres": [m.ordre("a2", "mission-arreter", "DCS.a", depuis=da), m.ordre("z0", "mission-annuler", "DCS.b", annule="inconnu")]},
                       {"retard": 1, "ordres": [m.ordre("z1", "mission-annuler", "DCS.b", annule="b1")]})
    m.finir(p)
    r = {x[0]: x[1:] for x in m.resultats()}
    ajoute("pilotage : deux instances en meme temps", "chacune son preavis : a en pause, b annulee", r, r.get("a1") == ("fait", "en pause") and r.get("b1") == ("refuse", "annul\u00e9"))
    ajoute("pilotage : annuler pendant le preavis (K10)", "les deux resultats : l'annule « refuse » « annule », mission-annuler « fait » « annule »", (r.get("b1"), r.get("z1")),
           r.get("b1") == ("refuse", "annul\u00e9") and r.get("z1") == ("fait", "annul\u00e9"))
    ajoute("pilotage : un ordre de mission a la fois, annulation d'un autre id", "a2 « trop tard : redemander » ; z0 « rien a annuler »", (r.get("a2"), r.get("z0")),
           r.get("a2") == ("refuse", "trop tard : redemander") and r.get("z0") == ("refuse", "rien \u00e0 annuler"))
    ajoute("pilotage : une liste par instance", "un envoi pour DCS.a et un pour DCS.b au moins", sorted({x["json"]["instance"] for x in m.srv.requetes("POST", MISSIONS)}),
           sorted({x["json"]["instance"] for x in m.srv.requetes("POST", MISSIONS)}) == ["DCS.a", "DCS.b"])
    m.arreter()


def passe_avec_ordres(m, *ordres, **kw):
    m.srv.poser_ordres({"ordres": list(ordres)}, **{})
    return m.lancer()


def porte_refus_sans_hook():
    m = Monde(instances=("DCS.a", "DCS.b", "DCS.c"), canal={"FinS": 4, "ReseauFinS": 6, "PostFinS": 8, "DelaiGetS": 3, "MajMaxS": 3})
    m.tenir("DCS.a")                                   # DCS tourne, pas de hook qui pilote (vie.txt vieux)
    m.vie("DCS.a", age=40)
    m.tenir("DCS.c")
    m.vie("DCS.c", version="1.10.0")
    passe_avec_ordres(m, m.ordre("p1", "mission-pause"), m.ordre("s1", "mission-pause", "DCS.b"), m.ordre("v1", "mission-pause", "DCS.c"), m.ordre("u1", "mission-pause", "DCS.zz"),
                      m.ordre("an", "mission-annuler", annule="rien"))
    r = {x[0]: x[1:] for x in m.resultats()}
    pret = ("refuse", "pas pr\u00eat : attend la prochaine mission")
    ok = r == {"p1": pret, "v1": pret, "u1": pret, "s1": ("refuse", "DCS arr\u00eat\u00e9"), "an": ("refuse", "rien \u00e0 annuler")}
    ajoute("pilotage : refus sans depot (L3)", "DCS arrete : « DCS arrete » ; hook muet depuis plus de 30 s, noyau plus ancien, instance inconnue : « pas pret » ; aucun ordre.txt", r,
           ok and not any(os.path.exists(m.cmd(i, "ordre.txt")) for i in ("DCS.a", "DCS.b", "DCS.c")))
    i = {n: m.instance_etat(n).get("pilotable") for n in ("DCS.a", "DCS.b", "DCS.c")}
    ajoute("pilotage : pilotable faux", "vie.txt de 40 s, absent ou d'un noyau 1.10.0 : false", i, i == {"DCS.a": False, "DCS.b": False, "DCS.c": False})
    m.arreter()


def porte_prise_et_retrait():
    court = {"FinS": 14, "ReseauFinS": 16, "PostFinS": 18, "DelaiGetS": 3, "MajMaxS": 8}
    # le retrait gagne : DCS tourne, le hook ne prend rien
    m = Monde(canal=court, pilote={"PriseS": 3})
    m.tenir()
    m.vie()
    passe_avec_ordres(m, m.ordre("t1", "mission-pause"))
    reste = sorted(f for f in os.listdir(m.cmd("DCS.a")) if f.startswith(("ordre", "prise", "pris")))
    ajoute("pilotage : pas pris a temps, l'agent retire (L3)", "« echec » « DCS n'a pas repondu », plus d'ordre.txt", f"{m.resultats()} ; {reste}",
           m.resultats() == [("t1", "echec", "DCS n'a pas r\u00e9pondu")] and not reste)
    m.arreter()
    # la prise gagne : un hook (ici le banc) prend l'ordre par le meme renommage ; l'agent n'a plus rien a retirer et ne le dit pas muet
    m = Monde(canal=court, pilote={"PriseS": 3, "ChargementS": 60})
    m.tenir()
    m.vie()
    m.srv.poser_ordres({"ordres": [m.ordre("t2", "mission-relancer")]})
    p = m.lancer_async()
    assert attendre(lambda: os.path.exists(m.cmd("DCS.a", "ordre.txt")))
    os.rename(m.cmd("DCS.a", "ordre.txt"), m.cmd("DCS.a", "prise.txt"))
    ecrire(m.cmd("DCS.a", "pris.txt"), ("\t".join(["RRPRIS", "1", "t2", "mission-relancer", "chargement", iso(), "", "", "1", "x", "x", "Alpha", "", "0", "", "", "", "", "", "", "fin"]) + "\n").encode())
    os.remove(m.cmd("DCS.a", "prise.txt"))
    time.sleep(6)
    pendant = m.resultats()
    ecrire(m.cmd("DCS.a", "resultat.txt"), "RRRESULTAT\t1\tt2\tfait\tmission relanc\u00e9e\tfin\n".encode("utf-8"))
    os.remove(m.cmd("DCS.a", "pris.txt"))
    m.finir(p)
    ajoute("pilotage : pris avant le retrait", "aucun « echec » ; « en-cours » « chargement », puis le resultat du hook", f"pendant {pendant} ; {m.en_cours('t2')} ; {m.resultats()}",
           not pendant and m.en_cours("t2") == ["chargement"] and m.resultats() == [("t2", "fait", "mission relanc\u00e9e")])
    m.arreter()
    # DCS s'arrete apres le depot
    m = Monde(canal=court, pilote={"PriseS": 30})
    m.tenir()
    m.vie()
    m.srv.poser_ordres({"ordres": [m.ordre("t3", "mission-pause")]})
    p = m.lancer_async()
    assert attendre(lambda: os.path.exists(m.cmd("DCS.a", "ordre.txt")))
    m.lacher()
    m.finir(p)
    ajoute("pilotage : DCS s'arrete apres le depot (L3)", "« echec » « DCS s'est arrete », plus d'ordre.txt", f"{m.resultats()}",
           m.resultats() == [("t3", "echec", "DCS s'est arr\u00eat\u00e9")] and not os.path.exists(m.cmd("DCS.a", "ordre.txt")))
    m.arreter()
    # chargement sans demarrage
    m = Monde(canal=court, pilote={"PriseS": 30, "ChargementS": 4})
    m.tenir()
    m.vie()
    m.srv.poser_ordres({"ordres": [m.ordre("t4", "mission-relancer")]})
    p = m.lancer_async()
    assert attendre(lambda: os.path.exists(m.cmd("DCS.a", "ordre.txt")))
    os.remove(m.cmd("DCS.a", "ordre.txt"))
    ecrire(m.cmd("DCS.a", "pris.txt"), ("\t".join(["RRPRIS", "1", "t4", "mission-relancer", "chargement", iso(), "", "", "1", "x", "x", "Alpha", "", "0", "", "", "", "", "", "", "fin"]) + "\n").encode())
    m.finir(p)
    ajoute("pilotage : chargement trop long", "apres le delai (5 min en vrai, 4 s ici) : « echec » « chargement trop long », pris.txt retire", f"{m.resultats()}",
           m.resultats() == [("t4", "echec", "chargement trop long")] and not os.path.exists(m.cmd("DCS.a", "pris.txt")))
    m.arreter()
    # annuler un ordre pas encore pris
    m = Monde(canal=court, pilote={"PriseS": 30})
    m.tenir()
    m.vie()
    m.srv.poser_ordres({"ordres": [m.ordre("t5", "mission-pause")]}, {"ordres": [m.ordre("t6", "mission-annuler", annule="t5")]})
    m.lancer()
    r = {x[0]: x[1:] for x in m.resultats()}
    ajoute("pilotage : annuler un ordre depose, pas encore pris", "l'agent le retire : les deux resultats « annule »", r,
           r == {"t5": ("refuse", "annul\u00e9"), "t6": ("fait", "annul\u00e9")} and not os.path.exists(m.cmd("DCS.a", "ordre.txt")))
    m.arreter()
    # tenu trop longtemps
    m = Monde(canal={"FinS": 4, "ReseauFinS": 6, "PostFinS": 8, "DelaiGetS": 3, "MajMaxS": 3}, pilote={"TenuS": -1})
    m.tenir()
    m.vie()
    passe_avec_ordres(m, m.ordre("t7", "mission-pause"))
    ajoute("pilotage : tenu depuis trop longtemps (L2)", "au-dela du delai (2 min en vrai) : « refuse » « trop tard : redemander », aucun depot", m.resultats(),
           m.resultats() == [("t7", "refuse", "trop tard : redemander")] and not os.path.exists(m.cmd("DCS.a", "ordre.txt")))
    m.arreter()


def porte_sans_reponse():
    court = {"FinS": 4, "ReseauFinS": 6, "PostFinS": 8, "DelaiGetS": 3, "MajMaxS": 3}
    m = Monde(canal=court)
    m.tenir()                                          # pas de vie.txt : un refus « pas pret »
    m.srv.regler_ordres_post(coupe=True)
    passe_avec_ordres(m, m.ordre("n1", "mission-pause"))
    n1 = len(m.requete_de_tout("n1"))
    m.srv.regler_ordres_post(coupe=False)
    m.lancer()
    n2 = len(m.requete_de_tout("n1"))
    m.lancer()
    n3 = len(m.requete_de_tout("n1"))
    ajoute("pilotage : un POST sans reponse (L4)", "un essai par passage ; repris au suivant ; rendu, il ne repart plus", f"{n1}, {n2}, {n3}", (n1, n2, n3) == (1, 2, 2))
    m.arreter()
    m = Monde(canal=court, pilote={"EssaiS": 3})
    m.tenir()
    m.srv.regler_ordres_post(coupe=True)
    passe_avec_ordres(m, m.ordre("n2", "mission-pause"))
    time.sleep(5)
    m.lancer()
    ajoute("pilotage : abandonne apres 15 min", "au-dela du delai (3 s ici) : plus d'essai, une ligne au journal, suivi vide",
           f"{len(m.requete_de_tout('n2'))} POST ; suivi {os.path.exists(m.cmd('DCS.a', 'suivi.txt'))}",
           len(m.requete_de_tout("n2")) == 1 and "abandonne" in m.journal() and not os.path.exists(m.cmd("DCS.a", "suivi.txt")))
    m.arreter()


def porte_liste():
    court = {"FinS": 8, "ReseauFinS": 10, "PostFinS": 12, "DelaiGetS": 3, "MajMaxS": 5}
    m = Monde(instances=("DCS.a", "DCS.b"), canal=court)
    m.dcs("DCS.a")
    m.dcs("DCS.b")
    m.srv.missions_statut = 404
    m.lancer()
    n = len(m.srv.requetes("POST", MISSIONS))
    ajoute("pilotage : liste, 404 (L7)", "une Ready Room plus ancienne : un envoi, plus aucun dans ce passage", n, n == 1)
    m.srv.missions_statut = 413
    m.lancer()
    n = len(m.srv.requetes("POST", MISSIONS)) - n
    ajoute("pilotage : liste refusee (413)", "une fois par instance, une ligne au journal", n, n == 2 and m.journal().count("cette liste ne repart pas") == 2)
    m.arreter()


def porte_case_decochee():
    court = {"FinS": 4, "ReseauFinS": 6, "PostFinS": 8, "DelaiGetS": 3, "MajMaxS": 3}
    for case in (False, None):
        m = Monde(case=case, canal=court)
        m.tenir()
        passe_avec_ordres(m, m.ordre("d1", "mission-pause"))
        g = m.srv.requetes("GET", "/api/agent/ordres")[0]["entetes"]
        e = m.instance_etat()
        ok = (g.get("X-RR-Agent-Ordres") == "rrlog,agent-maj,agent-version,diagnostic" and "pilotable" not in e and not m.srv.requetes("POST", MISSIONS)
              and not os.path.exists(m.cmd("DCS.a")) and "pilotage" not in m.journal() and m.resultats() == [("d1", "refuse", "refus\u00e9 sur le serveur")])
        ajoute("pilotage : case " + ("decochee" if case is False else "sans la cle"), "ni types annonces, ni pilotable, ni liste, ni dossier, ni ligne « pilotage » ; un ordre de mission : « refuse sur le serveur »",
               f"{g.get('X-RR-Agent-Ordres')} ; {m.resultats()}", ok)
        m.arreter()
    m = Monde(canal=court)
    m.dcs(joueurs=1)
    m.srv.poser_ordres({"statut": 204, "retard": 0.5})
    p = m.lancer_async()
    d = m.depuis()
    m.srv.poser_ordres({"ordres": [m.ordre("d2", "mission-pause", depuis=d, preavis_s=60)]})
    m.finir(p)
    assert attendre(lambda: os.path.exists(m.cmd("DCS.a", "pris.txt"))), "l'ordre n'est pas pris"
    m.cfg["pilotage_serveur"] = False
    m.ecrire_cfg()
    n = len(m.srv.requetes("POST", MISSIONS))
    m.lancer()
    ajoute("pilotage : case decochee pendant un preavis", "l'ordre est retire et rendu « refuse sur le serveur » ; le dossier commande est vide et retire ; plus de liste",
           f"{m.resultats('d2')} ; dossier {os.path.exists(m.cmd('DCS.a'))}",
           m.resultats("d2") == [("d2", "refuse", "refus\u00e9 sur le serveur")] and not os.path.exists(m.cmd("DCS.a")) and len(m.srv.requetes("POST", MISSIONS)) == n)
    m.arreter()


def etat_hook(m, inst="DCS.a"):
    """Le champ etat du etat.txt que le hook ecrit."""
    f = m.chemin(inst, "Logs", "ReadyRoom", "etat", "etat.txt")
    c = open(f, encoding="utf-8").read().split("\t") if os.path.exists(f) else []
    return c[3] if len(c) == 8 else None


def ligne_pris(ident, genre, etape, fin=None):
    return ("\t".join(["RRPRIS", "1", ident, genre, etape, iso(), fin or "", "", "1", "x", "x", "Alpha", "", "0", "", "", "", "", "", "", "fin"]) + "\n").encode()


def porte_course_prise_retrait():
    """La course de la prise et du retrait, avec le vrai hook, dans les deux sens."""
    court = {"FinS": 14, "ReseauFinS": 16, "PostFinS": 18, "DelaiGetS": 3, "MajMaxS": 8}
    # le retrait gagne : le hook est suspendu le temps que l'agent depose puis retire ; reveille, il ne joue rien
    m = Monde(canal=court, pilote={"PriseS": 3})
    m.dcs()
    d = m.depuis()
    m.hooks["DCS.a"].send_signal(signal.SIGSTOP)
    passe_avec_ordres(m, m.ordre("c1", "mission-pause", depuis=d))
    m.hooks["DCS.a"].send_signal(signal.SIGCONT)
    time.sleep(4)
    reste = sorted(f for f in os.listdir(m.cmd("DCS.a")) if f.startswith(("ordre", "prise", "pris", "resultat")))
    ajoute("pilotage : le retrait gagne, vrai hook", "« echec » « DCS n'a pas repondu » ; reveille, le hook ne prend ni ne joue rien, aucun resultat de sa part",
           f"{m.resultats()} ; {reste} ; etat {etat_hook(m)}", m.resultats() == [("c1", "echec", "DCS n'a pas r\u00e9pondu")] and not reste and etat_hook(m) == "en-cours")
    m.arreter()
    # la prise gagne : le hook prend aussitot ; l'agent, passe le delai de prise, n'a plus rien a retirer
    m = Monde(canal=court, pilote={"PriseS": 2})
    m.dcs(joueurs=1)
    m.srv.poser_ordres({"statut": 204, "retard": 0.5})
    p = m.lancer_async()
    d = m.depuis()
    m.srv.poser_ordres({"ordres": [m.ordre("c2", "mission-pause", depuis=d, preavis_s=7)]})
    m.finir(p)
    ajoute("pilotage : la prise gagne, vrai hook", "passe le delai de prise, aucun « echec » : le hook joue et rend « fait » une fois",
           f"{m.resultats()} ; etat {etat_hook(m)}", m.resultats() == [("c2", "fait", "en pause")] and etat_hook(m) == "en-pause")
    m.arreter()


def porte_decochee_en_plein_passage():
    """La case est relue a chaque tour du suivi."""
    court = {"FinS": 20, "ReseauFinS": 24, "PostFinS": 26, "DelaiGetS": 4, "MajMaxS": 12}
    for quoi in ("decochee", "illisible"):
        m = Monde(canal=court)
        m.dcs(joueurs=1)
        m.srv.poser_ordres({"statut": 204, "retard": 0.5})
        m.srv.regler_ordres(statut=204, retard=1)
        p = m.lancer_async()
        d = m.depuis()
        m.srv.poser_ordres({"ordres": [m.ordre("r1", "mission-pause", depuis=d, preavis_s=9)]})
        assert attendre(lambda: m.en_cours("r1"), 15), "pas de preavis"
        n_listes = len(m.srv.requetes("POST", MISSIONS))
        n_get = len(m.srv.requetes("GET", "/api/agent/ordres"))
        if quoi == "decochee":
            m.cfg["pilotage_serveur"] = False
            m.ecrire_cfg()
        else:
            ecrire(os.path.join(m.dir_envoi, "readyroom_envoi.json"), b"{")
        vite = attendre(lambda: m.resultats("r1"), 5)
        m.finir(p)
        g = [r["entetes"] for r in m.srv.requetes("GET", "/api/agent/ordres")][n_get + 1:]
        e = m.instance_etat()
        ok = (vite and m.resultats("r1") == [("r1", "refuse", "refus\u00e9 sur le serveur")] and etat_hook(m) == "en-cours" and bool(g)
              and all(h.get("X-RR-Agent-Pilotage-Serveur") == "0" and h.get("X-RR-Agent-Ordres") == "rrlog,agent-maj,agent-version,diagnostic" for h in g)
              and "pilotable" not in e and len(m.srv.requetes("POST", MISSIONS)) == n_listes and not os.path.exists(m.cmd("DCS.a")))
        ajoute("pilotage : case " + quoi + " en plein passage", "le preavis est retire et rendu « refuse sur le serveur » en quelques secondes, rien n'est joue ; au GET suivant en-tete 0 et types sans mission, etat sans pilotable ; plus de liste ; dossier retire",
               f"vite {vite} ; {m.resultats()} ; etat {etat_hook(m)} ; GET apres {[(h.get('X-RR-Agent-Pilotage-Serveur'), len(h.get('X-RR-Agent-Ordres', '').split(','))) for h in g][:3]} ; pilotable {'pilotable' in e} ; dossier {os.path.exists(m.cmd('DCS.a'))}", ok)
        m.arreter()


def porte_dossier_garde():
    """Le dossier ferme attend ce qui reste a rendre, et rien ne s'y joue."""
    court = {"FinS": 4, "ReseauFinS": 6, "PostFinS": 8, "DelaiGetS": 3, "MajMaxS": 3}

    def monde(**kw):
        m = Monde(case=False, canal=court, **kw)
        m.tenir()
        os.makedirs(m.cmd("DCS.a"))
        return m

    m = monde()
    ecrire(m.cmd("DCS.a", "pris.txt"), ligne_pris("g1", "mission-relancer", "chargement"))
    m.lancer()
    r1, en1 = m.resultats(), m.en_cours("g1")
    garde = os.path.exists(m.cmd("DCS.a", "ferme.txt")) and os.path.exists(m.cmd("DCS.a", "suivi.txt")) and os.path.exists(m.cmd("DCS.a", "pris.txt"))
    ecrire(m.cmd("DCS.a", "resultat.txt"), "RRRESULTAT\t1\tg1\tfait\tmission relanc\u00e9e\tfin\n".encode("utf-8"))
    os.remove(m.cmd("DCS.a", "pris.txt"))
    m.lancer()
    ajoute("pilotage : case decochee pendant un chargement", "rien n'est refuse, ferme.txt, suivi.txt et pris.txt restent ; le resultat du hook part au passage suivant, puis le dossier est retire",
           f"{r1} ; en-cours {en1} ; garde {garde} ; {m.resultats()} ; dossier {os.path.exists(m.cmd('DCS.a'))}",
           not r1 and en1 == ["chargement"] and garde and m.resultats() == [("g1", "fait", "mission relanc\u00e9e")] and not os.path.exists(m.cmd("DCS.a")))
    m.arreter()

    m = monde(pilote={"FermeS": 4, "ChargementS": 600})
    ecrire(m.cmd("DCS.a", "pris.txt"), ligne_pris("g2", "mission-relancer", "chargement"))
    m.lancer()
    avant = os.path.exists(m.cmd("DCS.a"))
    time.sleep(5)
    m.lancer()
    ajoute("pilotage : dossier ferme, 15 min au plus", "un chargement jamais conclu : le dossier reste, puis part au-dela du delai (15 min en vrai, 4 s ici)",
           f"avant {avant} ; apres {os.path.exists(m.cmd('DCS.a'))}", avant and not os.path.exists(m.cmd("DCS.a")))
    m.arreter()

    m = monde(cfg={"ordres": False})
    ecrire(m.cmd("DCS.a", "pris.txt"), ligne_pris("g3", "mission-relancer", "chargement"))
    ecrire(m.cmd("DCS.a", "ordre.txt"), "\t".join(["RRORDRE", "1", "g4", "mission-pause", iso(), "", "Alpha", "", "0", "", "", "fin"]).encode() + b"\n")
    m.lancer()
    ajoute("pilotage : case decochee et « ordres » false", "rien ne peut etre rendu : le dossier part aussitot", f"dossier {os.path.exists(m.cmd('DCS.a'))} ; {m.resultats()}",
           not os.path.exists(m.cmd("DCS.a")) and not m.resultats())
    m.arreter()

    m = monde()
    ecrire(m.cmd("DCS.a", "pris.tenu"), ligne_pris("g5", "mission-pause", "preavis", iso(60)))
    ecrire(m.cmd("DCS.a", "annule.txt"), "\t".join(["RRANNULE", "1", "g6", "g5", iso(), "fin"]).encode() + b"\n")
    m.lancer()
    r = {x[0]: x[1:] for x in m.resultats()}
    refus = ("refuse", "refus\u00e9 sur le serveur")
    ajoute("pilotage : preavis dans pris.tenu et annulation, case decochee", "les deux sont retires et rendus « refuse sur le serveur » ; dossier retire", f"{r} ; dossier {os.path.exists(m.cmd('DCS.a'))}",
           r == {"g5": refus, "g6": refus} and not os.path.exists(m.cmd("DCS.a")))
    m.arreter()

    m = monde()
    ecrire(m.cmd("DCS.a", "pris.txt"), ligne_pris("g7", "mission-relancer", "chargement"))
    m.lancer()
    ferme = os.path.exists(m.cmd("DCS.a", "ferme.txt"))
    m.cfg["pilotage_serveur"] = True
    m.ecrire_cfg()
    m.lancer()
    ajoute("pilotage : case recochee, le dossier ferme se rouvre", "ferme.txt retire", f"ferme {ferme} puis {os.path.exists(m.cmd('DCS.a', 'ferme.txt'))}",
           ferme and os.path.isdir(m.cmd("DCS.a")) and not os.path.exists(m.cmd("DCS.a", "ferme.txt")))
    m.arreter()


ESSAI_CESSION = r"""
param([string]$Envoi, [string]$Dossier)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Net.Http
function Get-ErreurInterne { param($Ex) return $Ex }
function Get-ConfigurationEnvoi { param($Chemin) return [pscustomobject]@{ PilotageServeur = $script:case } }
. (Join-Path $Envoi 'readyroom_maj.ps1')
. (Join-Path $Envoi 'readyroom_pilotage.ps1')
function Invoke-OrdresRequete { param($Methode, $Adresse, $Cfg, $Version, $Json, $DelaiS) $script:postes += $Adresse; return [pscustomobject]@{ Code = 200; Octets = $null; Erreur = '' } }
function Get-OrdresVersion { param($Paquet) return 'RRA-V0.0.0' }
$script:Debut = [pscustomobject]@{ Elapsed = [pscustomobject]@{ TotalSeconds = 1.0 } }
$script:OrdresSignal = Join-Path $Dossier 'signal'
$r = [ordered]@{}
$n = 0
foreach ($cas in 'sans', 'avec', 'decochee') {
    $script:postes = @()
    $script:case = ($cas -ne 'decochee')
    if ($cas -ne 'sans') { [System.IO.File]::WriteAllText($script:OrdresSignal, 'x') }
    $instances = @()
    foreach ($nom in 'DCS.a', 'DCS.b') {
        $i = Join-Path $Dossier ($cas + $nom)
        $c = [System.IO.Path]::Combine($i, 'Logs', 'ReadyRoom', 'commande')
        $null = New-Item -ItemType Directory -Force -Path $c
        $t = ''
        foreach ($k in 1, 2) { $t += (@('RRSUIVI', '1', ($nom + '-' + $k), 'mission-pause', (Format-EtatDate -Date ([DateTime]::UtcNow)), '', 'fait', 'en pause', '', '', 'fin') -join "`t") + "`n" }
        [System.IO.File]::WriteAllText((Join-Path $c 'suivi.txt'), $t)
        if ($cas -eq 'decochee') { [System.IO.File]::WriteAllText((Join-Path $c 'ordre.txt'), (@('RRORDRE', '1', ('o' + $nom), 'mission-pause', 'x', '', '', '', '0', '', '', 'fin') -join "`t") + "`n") }
        $instances += [pscustomobject]@{ Nom = $nom; Chemin = $i }
    }
    $script:PilCfg = [pscustomobject]@{ Adresse = 'https://x.exemple/api/agent/rrlog'; Jeton = 'j'; Ordres = $true; PilotageServeur = $true }
    $script:PilInstances = $instances
    $script:PilFermee = $false
    $script:PilEssayes = @{}
    Invoke-PilSuivi
    $r[$cas] = $script:postes.Count
    $r[$cas + '_ordres'] = @($instances | Where-Object { [System.IO.File]::Exists([System.IO.Path]::Combine($_.Chemin, 'Logs', 'ReadyRoom', 'commande', 'ordre.txt')) }).Count
    $r[$cas + '_b'] = @($script:postes | Where-Object { $_ -match 'DCS\.b' }).Count
}
$r | ConvertTo-Json -Compress
"""


def porte_cession_suivi():
    """Le signal de cession entre deux POST du suivi et entre deux instances."""
    d = tempfile.mkdtemp(prefix="rrpilced_")
    TMPS.append(d)
    script = os.path.join(d, "essai.ps1")
    ecrire(script, ESSAI_CESSION.encode("ascii"))
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", script, ENVOI, d], capture_output=True, timeout=120)
    try:
        v = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        v = {"erreur": (r.stdout + r.stderr).decode("utf-8", "replace")[-600:]}
    ok = (v.get("sans") == 4 and v.get("sans_b") == 2 and v.get("avec") == 1 and v.get("avec_b") == 0 and v.get("decochee") == 1 and v.get("decochee_ordres") == 0)
    ajoute("pilotage : le signal de cession dans le suivi", "sans signal 4 POST ; avec : un seul, la seconde instance attend ; case decochee : un POST au plus, mais les ordres des deux instances sont retires", v, ok)


ESSAI_DOSSIER = r"""
param([string]$Envoi, [string]$Dossier)
$ErrorActionPreference = 'Stop'
. (Join-Path $Envoi 'readyroom_maj.ps1')
function Get-ErreurInterne { param($Ex) return $Ex }
$i = Join-Path $Dossier 'DCS.a'
$c = [System.IO.Path]::Combine($i, 'Logs', 'ReadyRoom', 'commande')
$null = New-Item -ItemType Directory -Force -Path $c
$r = [ordered]@{}
$r.vide = (Test-MajOrdreEnCours -Instances @($i))
Set-Content -Path (Join-Path $c 'vie.txt') -Value 'x'
$r.vie = (Test-MajOrdreEnCours -Instances @($i))
Set-Content -Path (Join-Path $c 'pris.txt') -Value 'x'
$r.pris = (Test-MajOrdreEnCours -Instances @($i))
(Get-Item (Join-Path $c 'pris.txt')).LastWriteTimeUtc = [DateTime]::UtcNow.AddMinutes(-20)
$r.vieux = (Test-MajOrdreEnCours -Instances @($i))
Remove-CommandeDossier -Instance $i
$r.retire = (-not (Test-Path $c))
# un lien a la place du dossier : rien n'y est efface
$cible = Join-Path $Dossier 'ailleurs'
$null = New-Item -ItemType Directory -Force -Path $cible
Set-Content -Path (Join-Path $cible 'garde.txt') -Value 'x'
$null = New-Item -ItemType SymbolicLink -Path $c -Target $cible
Remove-CommandeDossier -Instance $i
$r.lien = ((Test-Path (Join-Path $cible 'garde.txt')) -and (Test-Path $c))
$r | ConvertTo-Json -Compress
"""


def porte_dossier_et_maj():
    d = tempfile.mkdtemp(prefix="rrpildos_")
    TMPS.append(d)
    script = os.path.join(d, "essai.ps1")
    ecrire(script, ESSAI_DOSSIER.encode("ascii"))
    os.makedirs(os.path.join(d, "monde"))
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", script, ENVOI, os.path.join(d, "monde")], capture_output=True, timeout=120)
    try:
        v = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        v = {"erreur": (r.stdout + r.stderr).decode("utf-8", "replace")[-600:]}
    ajoute("pilotage : mise a jour retenue (L5), dossier retire sans suivre un lien", "vide ou vie.txt seul : non ; pris.txt : oui ; de plus de 15 min : non ; retrait ; un lien : rien d'efface", v,
           v == {"vide": False, "vie": False, "pris": True, "vieux": False, "retire": True, "lien": True})
    txt = lire(os.path.join(ENVOI, "readyroom_maj.ps1"), "r")
    ok = re.search(r"if \(Test-MajOrdreEnCours -Instances \$instances\) \{.*?return\s*\}\s*\$inst = Invoke-MajInstallation", txt, re.S) is not None
    ajoute("pilotage : la garde precede l'installation (L5)", "Invoke-MajSurPasse ne pose rien tant qu'un ordre est en cours", ok, ok)


# ------------------------------------------------------------------ la pause automatique (1.12.0)
COURT = {"FinS": 4, "ReseauFinS": 6, "PostFinS": 8, "DelaiGetS": 3, "MajMaxS": 3}
PRIS = ("fait", "r\u00e9glage pris")


def pa(ident, regle, inst="DCS.a"):
    return {"id": ident, "type": "pause-auto", "emis": iso(), "instance": inst, "regle": regle}


def regle_de(m, inst="DCS.a"):
    f = m.cmd(inst, "regle.txt")
    return open(f, "rb").read() if os.path.isfile(f) else None


def ligne_regle(regle):
    return ("RRREGLE\t1\t%s\tfin\n" % regle).encode()


def vus_pause(m):
    return [{i["cle"]: i.get("pause_auto") for i in e["instances"]} for e in m.etats()]


def porte_pause_auto_regles():
    m = Monde(instances=("DCS.a", "DCS.b"), canal=COURT)          # DCS arrete : dcs.log libre, aucun hook
    passe_avec_ordres(m, pa("a1", "jamais"), pa("a2", "sans-joueur"), pa("a3", "dcs"), pa("a4", "chargement"), pa("b1", "sans-joueur", "DCS.b"),
                      pa("x1", "Jamais"), pa("x2", None), pa("u1", "jamais", "DCS.zz"))
    r = {x[0]: x[1:] for x in m.resultats()}
    inconnue = ("refuse", "r\u00e8gle inconnue")
    ajoute("pause auto : les quatre regles, deux instances, DCS arrete", "chacune « fait » « reglage pris » ; la derniere posee gagne ; une regle par instance ; ni ordre.txt",
           f"{r} ; {regle_de(m)} ; {regle_de(m, 'DCS.b')}",
           all(r.get(k) == PRIS for k in ("a1", "a2", "a3", "a4", "b1")) and len(m.resultats()) == 8 and regle_de(m) == ligne_regle("chargement")
           and regle_de(m, "DCS.b") == ligne_regle("sans-joueur") and not os.path.exists(m.cmd("DCS.a", "ordre.txt")) and not os.path.exists(m.cmd("DCS.b", "ordre.txt")))
    ajoute("pause auto : regle inconnue, instance inconnue", "comparaison exacte : « Jamais » et une regle absente sont refusees « regle inconnue » ; l'instance : le refus qui existe",
           (r.get("x1"), r.get("x2"), r.get("u1")), r.get("x1") == inconnue and r.get("x2") == inconnue and r.get("u1") == ("refuse", "pas pr\u00eat : attend la prochaine mission"))
    v = vus_pause(m)
    ajoute("pause auto : pause_auto dans l'etat et sa signature (M2)", "DCS arrete : « dcs » au depart, puis un second POST de l'etat porte par le seul changement de regle",
           v, v == [{"DCS.a": "dcs", "DCS.b": "dcs"}, {"DCS.a": "chargement", "DCS.b": "sans-joueur"}])
    m.srv.poser_ordres({"ordres": [pa("o1", "jamais")]}, {"ordres": [pa("o2", "dcs")]})
    m.lancer()
    ajoute("pause auto : deux ordres de suite", "les deux « fait » ; la derniere reste",
           f"{m.resultats('o1')} {m.resultats('o2')} ; {regle_de(m)}", m.resultats("o1") == [("o1",) + PRIS] and m.resultats("o2") == [("o2",) + PRIS] and regle_de(m) == ligne_regle("dcs"))
    passe_avec_ordres(m, pa("o1", "jamais"))
    ajoute("pause auto : un ordre remis", "ni rejoue ni rendu une seconde fois", f"{m.resultats('o1')} ; {regle_de(m)}",
           len(m.resultats("o1")) == 1 and regle_de(m) == ligne_regle("dcs") and "o1 : deja depose" in m.journal())
    m.arreter()


def porte_pause_auto_etat():
    m = Monde(canal=COURT)
    noyau = m.chemin("DCS.a", "Scripts", "ReadyRoom", "readyroom_agent_noyau.lua")

    def poser_noyau(v):
        ecrire(noyau, re.sub(rb'RR_VERSION = "[^"]*"', lambda _m: b'RR_VERSION = "%s"' % v.encode(), lire(os.path.join(RACINE, "readyroom_agent_noyau.lua")), count=1))

    vu = []

    def releve(nom):
        m.lancer()
        vu.append((nom, m.instance_etat().get("pause_auto", "absente")))

    releve("sans rien")
    m.vie(version="1.11.0")
    releve("vie 1.11.0")
    m.vie(version="1.11.0", age=40)
    releve("vie 1.11.0 vieille")
    ecrire(m.cmd("DCS.a", "regle.txt"), ligne_regle("jamais"))
    m.vie(version="1.12.0")
    releve("vie 1.12.0")
    poser_noyau("1.11.0")
    releve("noyau pose 1.11.0")
    poser_noyau("1.12.0")
    releve("noyau pose 1.12.0")
    if os.path.exists(m.cmd("DCS.a", "vie.txt")):
        os.remove(m.cmd("DCS.a", "vie.txt"))
    m.tenir()
    ecrire(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat", "api.txt"), ("RRAPI\t1\t%s\t1.10.0\tx\tfin\n" % iso(-5)).encode())
    releve("DCS tourne, 1.10.0 en service")
    m.lacher()
    releve("DCS arrete")
    ecrire(m.cmd("DCS.a", "regle.txt"), b"RRREGLE\t1\tparfois\tfin\n")
    releve("regle illisible")
    m.cfg["pilotage_serveur"] = False
    m.ecrire_cfg()
    releve("case decochee")
    attendu = [("sans rien", "dcs"), ("vie 1.11.0", "absente"), ("vie 1.11.0 vieille", "dcs"), ("vie 1.12.0", "jamais"), ("noyau pose 1.11.0", "absente"),
               ("noyau pose 1.12.0", "jamais"), ("DCS tourne, 1.10.0 en service", "absente"), ("DCS arrete", "jamais"), ("regle illisible", "dcs"), ("case decochee", "absente")]
    ajoute("pause auto : pause_auto present ou absent (M2)", "absente avec un signe de vie, un noyau pose ou un noyau en service (DCS tourne) d'avant la 1.12.0, et case decochee ; sinon la regle, « dcs » a defaut", vu, vu == attendu)
    m.arreter()


def porte_pause_auto_case():
    m = Monde(canal=COURT)
    passe_avec_ordres(m, pa("r1", "jamais"))
    avant = regle_de(m)
    m.cfg["pilotage_serveur"] = False
    m.ecrire_cfg()
    passe_avec_ordres(m, pa("r2", "jamais"))
    parti = not os.path.exists(m.cmd("DCS.a"))
    m.cfg["pilotage_serveur"] = True
    m.ecrire_cfg()
    m.lancer()
    e = m.instance_etat()
    ajoute("pause auto : case decochee puis recochee (M3)", "decochee : un ordre est refuse, regle.txt part avec le dossier ; recochee : « dcs »",
           f"avant {avant} ; parti {parti} ; {m.resultats('r2')} ; {e.get('pause_auto')} ; {regle_de(m)}",
           avant == ligne_regle("jamais") and parti and m.resultats("r2") == [("r2", "refuse", "refus\u00e9 sur le serveur")] and e.get("pause_auto") == "dcs" and regle_de(m) is None)
    passe_avec_ordres(m, pa("r3", "sans-joueur"))
    m.tenir()                                                     # DCS tourne : le chargement en cours retient le dossier ferme
    ecrire(m.cmd("DCS.a", "pris.txt"), ligne_pris("g9", "mission-relancer", "chargement"))
    m.cfg["pilotage_serveur"] = False
    m.ecrire_cfg()
    m.lancer()
    garde = os.path.isdir(m.cmd("DCS.a")) and regle_de(m) is None
    m.cfg["pilotage_serveur"] = True
    m.ecrire_cfg()
    m.lancer()
    ajoute("pause auto : le dossier ferme qui attend", "la regle s'efface des la case decochee, meme si le dossier attend ; recochee, elle repart de « dcs »",
           f"garde {garde} ; {regle_de(m)} ; {m.instance_etat().get('pause_auto')}", garde and regle_de(m) is None and m.instance_etat().get("pause_auto") == "dcs")
    m.arreter()


def porte_pause_auto_illisible():
    """Une configuration illisible un instant n'efface pas la regle (addendum 1, A2)."""
    m = Monde(canal={"FinS": 12, "ReseauFinS": 14, "PostFinS": 16, "DelaiGetS": 4, "MajMaxS": 8})
    passe_avec_ordres(m, pa("i1", "jamais"))
    m.srv.regler_ordres(statut=204, retard=1)
    n = len(m.srv.requetes("GET", "/api/agent/ordres"))
    p = m.lancer_async()
    assert attendre(lambda: len(m.srv.requetes("GET", "/api/agent/ordres")) > n, 30), "pas de GET"
    ecrire(os.path.join(m.dir_envoi, "readyroom_envoi.json"), b"{")          # tronquee
    ferme = attendre(lambda: os.path.exists(m.cmd("DCS.a", "ferme.txt")), 8)
    m.finir(p)
    pendant = regle_de(m)
    m.ecrire_cfg()                                                           # retablie
    m.lancer()
    e = m.instance_etat()
    ajoute("pause auto : configuration tronquee puis retablie (A2)", "le pilotage s'arrete (ferme.txt), regle.txt reste ; au passage suivant le dossier se rouvre, la regle est la",
           f"ferme {ferme} ; {pendant} ; {regle_de(m)} ; {e.get('pause_auto')}",
           ferme and pendant == ligne_regle("jamais") and regle_de(m) == ligne_regle("jamais") and not os.path.exists(m.cmd("DCS.a", "ferme.txt"))
           and e.get("pause_auto") == "jamais")
    m.arreter()


def porte_pause_auto_ecriture():
    m = Monde(instances=("DCS.a", "DCS.b"), canal=COURT)
    os.makedirs(m.cmd("DCS.a", "regle.txt"))                       # un dossier a la place du fichier
    ailleurs = os.path.join(m.racine, "ailleurs")
    os.makedirs(ailleurs)
    os.symlink(ailleurs, m.cmd("DCS.b"))
    passe_avec_ordres(m, pa("e1", "jamais"), pa("l1", "jamais", "DCS.b"))
    r = {x[0]: x[1:] for x in m.resultats()}
    ajoute("pause auto : reglage non ecrit ; un lien", "« echec » « reglage non ecrit » ; a travers un lien, rien ne s'ecrit", f"{r} ; {os.listdir(ailleurs)}",
           r.get("e1") == ("echec", "r\u00e9glage non \u00e9crit") and r.get("l1") == ("refuse", "pas pr\u00eat : attend la prochaine mission") and not os.listdir(ailleurs))
    m.arreter()


def porte_pause_auto_hook():
    """Le fichier que l'agent ecrit, lu par le vrai hook."""
    m = Monde(canal={"FinS": 18, "ReseauFinS": 20, "PostFinS": 22, "DelaiGetS": 3, "MajMaxS": 8})
    m.dcs(joueurs=0)
    m.srv.poser_ordres({"statut": 204, "retard": 0.5})
    p = m.lancer_async()
    m.depuis()
    m.srv.poser_ordres({"ordres": [pa("h1", "sans-joueur")]})
    en_pause = attendre(lambda: etat_hook(m) == "en-pause", 8)
    m.srv.poser_ordres({"ordres": [pa("h2", "jamais")]})
    repris = attendre(lambda: etat_hook(m) == "en-cours", 8)
    m.finir(p)
    ajoute("pause auto : effet immediat, vrai hook", "sans joueur : « sans-joueur » met en pause, « jamais » reprend, en quelques secondes", f"pause {en_pause} ; reprise {repris} ; {m.resultats()}",
           en_pause and repris and m.resultats() == [("h1",) + PRIS, ("h2",) + PRIS])
    m.arreter()


ESSAI_FIN = r"""
param([string]$Envoi, [string]$Dossier)
$ErrorActionPreference = 'Stop'
# les vrais modules, leurs vraies constantes (270, 290 s), une horloge doublee ; DCS, le hook et le reseau sont des doublures
foreach ($n in 'readyroom_maj.ps1', 'readyroom_pilotage.ps1', 'readyroom_depot.ps1', 'readyroom_etat.ps1', 'readyroom_ordres.ps1') { [System.IO.File]::Copy((Join-Path $Envoi $n), (Join-Path $Dossier $n), $true) }
Add-Type -AssemblyName System.Net.Http
function Get-ErreurInterne { param($Ex) return $Ex }
function Get-ConfigurationEnvoi { param($Chemin) return [pscustomobject]@{ PilotageServeur = $true } }
. (Join-Path $Dossier 'readyroom_maj.ps1')
. (Join-Path $Dossier 'readyroom_pilotage.ps1')
function Invoke-OrdresRequete { param($Methode, $Adresse, $Cfg, $Version, $Json, $DelaiS) $script:postes += (($Adresse -replace '.*/', '') + ' ' + $Json); return [pscustomobject]@{ Code = 200; Octets = $null; Erreur = '' } }
function Get-OrdresVersion { param($Paquet) return 'RRA-V0.0.0' }
function Invoke-OrdreUn { param($Cfg, $Paquet, $Type, $Id) $script:joues += $Type; return [pscustomobject]@{ Statut = 'fait'; Detail = ''; Installee = ($Type -ceq 'agent-maj') } }
function Test-PilArret { param($Instance) return $false }
function Test-PilPilotable { param($Instance) return $true }
$script:OrdresJournal = { param($t) $script:journal += $t }
$script:PilJournal = { param($t) $script:journal += $t }
$script:OrdresMission = { param($x, $id, $type, $recu) Invoke-PilOrdre -X $x -Id $id -Type $type -RecuS $recu }
$script:OrdresMissionConnu = { param($id) Test-PilConnu -Id $id }
$cfg = [pscustomobject]@{ Adresse = 'https://x.exemple/api/agent/rrlog'; Jeton = 'j'; Dossier = 'd'; MajMode = 'prevenir'; MajPilotage = $false; Ordres = $true; PilotageServeur = $true }
$base = 'https://x.exemple/api/agent/ordres'
$script:PilCfg = $cfg
$script:PilPaquet = $Dossier
$script:PilFermee = $false
function Au { param([double]$S) $script:Debut = [pscustomobject]@{ Elapsed = [pscustomobject]@{ TotalSeconds = $S } } }
function Remise { $script:joues = @(); $script:postes = @(); $script:journal = @(); $script:OrdresIds = @{}; $script:OrdresTraites = 0; $script:PilEssayes = @{}; $script:PilPostes = 0 }
function Instance {
    param($Nom)
    $i = Join-Path $Dossier $Nom
    $c = [System.IO.Path]::Combine($i, 'Logs', 'ReadyRoom', 'commande')
    $null = [System.IO.Directory]::CreateDirectory($c)
    $script:PilInstances = @([pscustomobject]@{ Nom = $Nom; Chemin = $i })
    return $c
}
function Ordre { param($I, $T, $Inst) return [pscustomobject]@{ id = $I; type = $T; instance = $Inst; mission = 'm1'; regle = 'jamais'; annule = 'c0'; preavis_s = 0; preavis_texte = ''; attendue = 'Alpha'; attendue_depuis = $null } }
function Recevoir { param([object[]]$Ordres) return Invoke-OrdresListe -Cfg $cfg -Paquet $Dossier -Base $base -Version 'RRA-V0.0.0' -Liste $Ordres }
function Finals { param($Id) return @($script:postes | Where-Object { $_.StartsWith($Id + ' ') -and (-not $_.Contains('"statut":"en-cours"')) }) }
function La { param($C, $N) return [System.IO.File]::Exists((Join-Path $C $N)) }
function Refus { param($Ids, $Detail) return @($script:postes | Where-Object { $_ -cmatch ('^(' + $Ids + ') \{"statut":"refuse","detail":"' + $Detail + '"') }).Count }
$r = [ordered]@{}

# chaque type de mission recu a 272 et a 288 s, remis une seconde fois, puis le passage suivant
foreach ($s in 272, 288) {
    $n = 0
    foreach ($t in 'mission-charger', 'mission-relancer', 'mission-pause', 'mission-reprendre', 'mission-arreter', 'mission-annuler', 'pause-auto') {
        $n++
        $nom = 'DCS.' + $s + '-' + $n
        $id = 'o' + $s + '-' + $n
        $c = Instance $nom
        if ($t -ceq 'mission-annuler') { [System.IO.File]::WriteAllText((Join-Path $c 'ordre.txt'), ((@('RRORDRE', '1', 'c0', 'mission-pause', 'x', '', '', '', '0', '', '', 'fin') -join "`t") + "`n")) }
        Remise; Au $s
        $v = Recevoir @((Ordre $id $t $nom))
        $a = @(Finals $id).Count
        $depose = La $c 'ordre.txt'
        $null = Recevoir @((Ordre $id $t $nom))
        $b = @(Finals $id).Count
        if ($depose) {          # le hook prend l'ordre et le rend
            [System.IO.File]::Delete((Join-Path $c 'ordre.txt'))
            [System.IO.File]::WriteAllText((Join-Path $c 'resultat.txt'), ((@('RRRESULTAT', '1', $id, 'fait', 'x', 'fin') -join "`t") + "`n"))
        }
        Au 5; $script:PilEssayes = @{}; Invoke-PilSuivi; Invoke-PilSuivi
        $f = @(Finals $id)
        $r[($t + ' ' + $s)] = @([string]$v.Ferme, $a, $b, [bool]$depose, $f.Count, [bool](($f -join ';').Contains('"statut":"fait"')), @($script:postes | Where-Object { $_.Contains('canal ferme') }).Count)
    }
}

# apres une mise a jour installee (les ordres de mission passent d'abord : le tri est double pour que agent-maj passe avant eux)
$c = Instance 'DCS.maj'
Remise; Au 5
$vrai = ${function:Test-OrdresDeMission}
$script:tri = 3
function Test-OrdresDeMission { param([string]$Type) if ($script:tri -gt 0) { $script:tri--; return $false }; return (& $vrai $Type) }
$v = Recevoir @((Ordre 'i1' 'agent-maj' 'DCS.maj'), (Ordre 'm1' 'mission-pause' 'DCS.maj'), (Ordre 'p1' 'pause-auto' 'DCS.maj'))
${function:Test-OrdresDeMission} = $vrai
$r.maj = @([string]$v.Ferme, (@($script:joues) -join ','), (Refus 'm1|p1' 'trop tard : redemander'), [bool](La $c 'ordre.txt'), [bool](La $c 'regle.txt'))

# la cession
$c = Instance 'DCS.cede'
Remise; Au 5
$script:OrdresSignal = Join-Path $Dossier 'signal'
[System.IO.File]::WriteAllText($script:OrdresSignal, 'x')
$v = Recevoir @((Ordre 'm3' 'mission-pause' 'DCS.cede'), (Ordre 'p3' 'pause-auto' 'DCS.cede'), (Ordre 'x3' 'type-inconnu' 'DCS.cede'))
$r.cede = @([string]$v.Ferme, (Refus 'm3|p3' 'trop tard : redemander'), (Refus 'x3' 'canal ferme'), [bool](La $c 'ordre.txt'), [bool](La $c 'regle.txt'))
$script:OrdresSignal = $null

# un ordre d'entretien a 272 s : inchange
Remise; Au 272
$v = Recevoir @((Ordre 'g1' 'agent-version' 'x'), (Ordre 'x4' 'type-inconnu' 'x'))
$gardes = [System.IO.File]::ReadAllText((Get-OrdresGardeChemin))
$r.entretien = @([string]$v.Ferme, @($script:joues).Count, @($script:postes).Count, (Refus 'x4' 'canal ferme'), [bool]$gardes.StartsWith("g1`tagent-version`t"),
    @($script:journal | Where-Object { $_.StartsWith('ordres non traites') }).Count)

# le plafond de 30 ne change pas
$c = Instance 'DCS.plein'
Remise; $script:OrdresTraites = 30; Au 272
$null = Recevoir @((Ordre 'p5' 'pause-auto' 'DCS.plein'))
$r.plein = @((Refus 'p5' 'trop d ordres dans ce passage'), [bool](La $c 'regle.txt'))
$r | ConvertTo-Json -Depth 4 -Compress
"""


def porte_fin_de_passage():
    d = tempfile.mkdtemp(prefix="rrpilfin_")
    TMPS.append(d)
    script = os.path.join(d, "essai.ps1")
    ecrire(script, ESSAI_FIN.encode("ascii"))
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", script, ENVOI, d], capture_output=True, timeout=120)
    try:
        v = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        v = {"erreur": (r.stdout + r.stderr).decode("utf-8", "replace")[-1500:]}
    mauvais = {}
    for s in (272, 288):
        for t in TYPES_HOOK.split(","):
            depose = t not in ("mission-annuler", "pause-auto")
            tout_de_suite = 1 if (s == 272 and not depose) else 0
            attendu = ["duree", tout_de_suite, tout_de_suite, depose, 1, True, 0]
            if v.get("%s %d" % (t, s)) != attendu:
                mauvais["%s %d" % (t, s)] = v.get("%s %d" % (t, s))
    ajoute("pause auto : un ordre recu a 272 ou 288 s (M4)", "chacun des sept types : joue une fois (remis : rien de plus), rendu une fois, a 288 s au passage suivant, jamais « canal ferme »",
           mauvais or v.get("erreur", "14 cas"), not mauvais and "erreur" not in v)
    ajoute("pause auto : canal ferme pour une autre raison (M5)", "mise a jour installee ou cession : « trop tard : redemander », rien n'est depose ; un autre type : « canal ferme »",
           (v.get("maj"), v.get("cede")), v.get("maj") == ["mise a jour installee", "agent-maj", 2, False, False] and v.get("cede") == ["cede", 2, 1, False, False])
    ajoute("pause auto : l'entretien et le plafond inchanges", "a 272 s : agent-version garde sans POST, un type inconnu « canal ferme », une ligne ; au-dela de 30 : refuse",
           (v.get("entretien"), v.get("plein")), v.get("entretien") == ["duree", 0, 1, 1, True, 1] and v.get("plein") == [1, False])


# ---------------------------------------------------------------- le depot et la suppression de missions (1.13.0)
ACCENT = "Neuve \u00c9t\u00e9 (2).miz"
AJOUTEE, REMPLACEE, SUPPRIMEE = "mission ajout\u00e9e", "mission remplac\u00e9e", "mission supprim\u00e9e"
GARDEE = "retir\u00e9e de la liste, fichier gard\u00e9"
NON_RECU, NON_ECRIT = ("echec", "fichier non re\u00e7u"), ("echec", "fichier non \u00e9crit")
REFUS_FICHIER, EXISTE = ("refuse", "fichier refus\u00e9"), ("refuse", "existe d\u00e9j\u00e0")
TRASH = r"\d{8}-\d{6}_.+\.miz\.corbeille"
FICHIERS = "/api/agent/missions/fichiers/"


def miz(texte="x", entree="mission", bourrage=0):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        z.writestr(zipfile.ZipInfo(entree, (2026, 1, 1, 0, 0, 0)), "mission = { %s }" % texte)          # date fixe : memes textes, memes octets
        if bourrage:
            z.writestr(zipfile.ZipInfo("l10n/bourrage", (2026, 1, 1, 0, 0, 0)), b"\x5a" * bourrage)
    return b.getvalue()


def lu(f):
    return open(f, "rb").read() if os.path.isfile(f) else None


class Depot(Monde):
    def __init__(self, *a, **kw):
        kw.setdefault("canal", {"FinS": 14, "ReseauFinS": 16, "PostFinS": 18, "DelaiGetS": 4, "MajMaxS": 8})
        super().__init__(*a, **kw)

    def miz_de(self, nom, inst="DCS.a"):
        return self.chemin(inst, "Missions", nom)

    def poser(self, nom, octets, inst="DCS.a"):
        ecrire(self.miz_de(nom, inst), octets)
        return self.miz_de(nom, inst)

    def liste_txt(self, chemins, inst="DCS.a"):
        ecrire(self.chemin(inst, "banc_liste.txt"), "".join(c + "\n" for c in chemins).encode("utf-8"))

    def faux_hook(self, inst="DCS.a", cours=None, missions=(), version="1.13.0", dossier=True):
        """DCS tourne et un hook a jour a ecrit vie.txt et chemins.txt, mais ne prend aucun ordre. missions : [(id, chemin)] ; cours : (id, chemin)."""
        self.tenir(inst)
        self.vie(inst, version=version)
        if dossier:
            os.makedirs(self.chemin(inst, "Missions"), exist_ok=True)
        cid, cch = cours or ("", "")
        t = "\t".join(["RRCHEMINS", "1", cid, cch, "fin"]) + "\n" + "".join("%s\t%s\tfin\n" % m for m in missions)
        ecrire(self.cmd(inst, "chemins.txt"), t.encode("utf-8"))

    def ids(self, inst="DCS.a"):
        f = self.cmd(inst, "chemins.txt")
        assert attendre(lambda: os.path.exists(f) and len(open(f, encoding="utf-8").read().splitlines()) > 1), "pas de chemins.txt"
        return {l.split("\t")[1]: l.split("\t")[0] for l in open(f, encoding="utf-8").read().splitlines()[1:]}

    def servir(self, ident, corps, **kw):
        self.srv.servir(FICHIERS + ident, corps, **kw)

    def deposer(self, ident, nom, corps, inst="DCS.a", remplacer=None, octets=None, sha=None, servir=True, **kw):
        if servir:
            self.servir(ident, corps, **kw)
        return {"id": ident, "type": "mission-deposer", "emis": iso(), "instance": inst, "nom": nom, "octets": len(corps) if octets is None else octets,
                "sha256": hashlib.sha256(corps).hexdigest() if sha is None else sha, "remplacer": remplacer}

    def supprimer(self, ident, mission, inst="DCS.a"):
        return {"id": ident, "type": "mission-supprimer", "emis": iso(), "instance": inst, "mission": mission}

    def gets(self, ident=None):
        return [r for r in self.srv.recus if r["methode"] == "GET" and r["chemin"].startswith(FICHIERS + (ident or ""))]

    def corbeille(self, inst="DCS.a"):
        d = self.miz_de("ReadyRoom-corbeille", inst)
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def provisoires(self, inst="DCS.a"):
        d = self.chemin(inst, "Missions")
        return [f for f in os.listdir(d) if f.endswith(".rrdepot")] if os.path.isdir(d) else []

    def r(self):
        return {x[0]: x[1:] for x in self.resultats()}

    def passes(self, idents, n=4, attente=0):
        """Des passages jusqu'a ce que chacun de ces ordres ait son resultat (n au plus)."""
        for _ in range(n):
            self.lancer()
            if all(i in self.r() for i in idents):
                return
            time.sleep(attente)

    def suivi_vide(self, inst="DCS.a"):
        return not os.path.exists(self.cmd(inst, "depot.txt")) and not os.path.exists(self.cmd(inst, "ordre.txt"))


def porte_depot_module():
    f = os.path.join(ENVOI, "readyroom_depot.ps1")
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(ici, "analyse_ast.ps1"), f], capture_output=True, timeout=120)
    A = json.loads(r.stdout.decode("utf-8"))
    T = lire(f)
    ps7 = {"TernaryExpressionAst", "PipelineChainAst", "NullConditionalMemberAccessAst", "NullConditionalIndexExpressionAst", "QuestionQuestion", "QuestionDot", "AndAnd", "OrOr", "Question"}
    mauvais = sorted(ps7 & (set(A["types"]) | set(A["jetons"])))
    if A["erreurs"]:
        mauvais.append("erreurs d'analyse")
    if not all(b < 128 for b in T) or T.startswith(b"\xef\xbb\xbf") or b"\r" in T:
        mauvais.append("ASCII, BOM ou CR")
    s = T.decode("utf-8", "replace")
    for rx in (r"Invoke-WebRequest", r"Invoke-RestMethod", r"Invoke-Expression", r"Start-Process", r"Remove-Item", r"Set-Content", r"Add-Content", r"Out-File", r"ExtractToFile", r"ExtractToDirectory",
               r"\$IsLinux", r"\$IsWindows"):
        if re.search(rx, s):
            mauvais.append(rx)
    if len(re.findall(r"SendAsync\(", s)) != 1 or "AllowAutoRedirect = $false" not in s:
        mauvais.append("un seul appel reseau, sans redirection")
    ajoute("depot : module a part, 5.1", "sans erreur d'analyse, ASCII sans BOM, rien de propre a PowerShell 7, un seul appel reseau sans redirection, rien d'extrait", mauvais or "aucun ecart", not mauvais)


def porte_depot_nominal():
    m = Depot()
    meme = m.poser("Deja.miz", miz("deja"))
    avant = os.stat(meme).st_mtime_ns
    m.dcs()
    neuf = miz("neuf", bourrage=300000)
    m.srv.poser_ordres({"ordres": [m.deposer("d-neuf", ACCENT, neuf)]}, {"retard": 2, "ordres": [m.deposer("d-meme", "Deja.miz", miz("deja"), servir=False)]})
    m.passes(["d-neuf", "d-meme"], 2)
    r = m.r()
    g = m.gets()
    ajoute("depot : un fichier neuf, accents, espaces et parentheses", "« en-cours » « telechargement » puis « fait » « mission ajoutee » ; le fichier a sa place, entier ; aucun provisoire ni ligne en attente",
           f"{m.en_cours('d-neuf')} ; {r.get('d-neuf')} ; {m.provisoires()}",
           m.en_cours("d-neuf") == ["t\u00e9l\u00e9chargement"] and r.get("d-neuf") == ("fait", AJOUTEE) and lu(m.miz_de(ACCENT)) == neuf and not m.provisoires() and m.suivi_vide())
    ajoute("depot : le telechargement", "un GET de .../missions/fichiers/<id>, le meme jeton, la version ; pas de telechargement pour un contenu deja la",
           f"{[x['chemin'] for x in g]}", len(g) == 1 and g[0]["chemin"] == FICHIERS + "d-neuf" and g[0]["entetes"].get("Authorization") == "Bearer " + JETON
           and bool(g[0]["entetes"].get("X-RR-Agent-Version")))
    ajoute("depot : le meme contenu deja la, hors de la liste", "ajoute a la liste sans rien ecrire", f"{r.get('d-meme')} ; mtime inchange {os.stat(meme).st_mtime_ns == avant}",
           r.get("d-meme") == ("fait", AJOUTEE) and os.stat(meme).st_mtime_ns == avant)
    listes = [x["json"] for x in m.srv.requetes("POST", MISSIONS)]
    noms = [x["nom"] for x in listes[-1]["missions"]] if listes else []
    ajoute("depot : la liste envoyee porte les deux missions, sans chemin", "Neuve Ete (2) et Deja, aucun chemin", noms,
           "Neuve \u00c9t\u00e9 (2)" in noms and "Deja" in noms and m.saved not in json.dumps(listes) and not os.path.exists(m.cmd("DCS.a", "missions.txt") + ".tmp"))
    j = m.journal()
    ajoute("depot : le journal", "identifiant, type, resultat ; ni nom, ni chemin, ni jeton", [l for l in j.splitlines() if "d-neuf" in l],
           "d-neuf mission-deposer : depose" in j and "d-neuf mission-deposer : fait" in j and JETON not in j and m.saved not in j and "Neuve" not in j and "Deja" not in j)
    m.arreter()


def porte_depot_taille():
    m = Depot(canal={"FinS": 40, "ReseauFinS": 45, "PostFinS": 50, "DelaiGetS": 6, "MajMaxS": 30})
    m.dcs()
    plein = miz("plein", bourrage=104857600 - len(miz("plein", bourrage=1)) + 1)
    assert len(plein) == 104857600
    t0 = time.monotonic()
    m.srv.poser_ordres({"ordres": [m.deposer("max", "Plein.miz", plein), m.deposer("trop", "Trop.miz", b"x", octets=104857601, servir=False)]})
    m.passes(["max", "trop"], 2)
    r = m.r()
    ajoute("depot : 100 Mio exactement, et un octet de plus", "100 Mio : « mission ajoutee », entier ; 100 Mio + 1 : « fichier refuse », aucun GET", f"{r} ; {time.monotonic() - t0:.0f} s",
           r.get("max") == ("fait", AJOUTEE) and os.path.getsize(m.miz_de("Plein.miz")) == 104857600 and r.get("trop") == REFUS_FICHIER and not m.gets("trop") and not m.provisoires())
    m.arreter()


def porte_depot_refus():
    m = Depot(instances=("DCS.a", "DCS.b", "DCS.c", "DCS.d"))
    courante = m.poser("Courante.miz", miz("courante"))
    autre = m.poser("Autre.miz", miz("autre"))
    liste = m.poser("Liste.miz", miz("liste"))
    cours = ("c1", courante)
    m.faux_hook("DCS.a", cours=cours, missions=[cours, ("l1", liste)])
    m.vie("DCS.b", version="1.13.0")          # DCS arrete
    m.faux_hook("DCS.c", version="1.12.0")
    m.faux_hook("DCS.d", dossier=False)
    ailleurs = tempfile.mkdtemp(prefix="rrjonc_")
    TMPS.append(ailleurs)
    os.symlink(ailleurs, m.chemin("DCS.d", "Missions"))
    os.makedirs(m.chemin("DCS.a", "Missions", "Dossier.miz"))
    noms = ["a/b.miz", "a\\b.miz", "..\\b.miz", "C:b.miz", "a?.miz", "a\tb.miz", "CON.miz", "com1.miz", "Nul .miz", "lpt9.x.miz", "x.miz.", "x.miz ", ".miz", "x.txt", "a" * 97 + ".miz"]
    corps = miz("z")
    ordres = [m.deposer("n%d" % i, n, corps, servir=False) for i, n in enumerate(noms)]
    autres = [m.deposer("o0", "a.miz", corps, octets=0, servir=False), m.deposer("o1", "a.miz", corps, octets="12", servir=False), m.deposer("o2", "a.miz", corps, sha="zz", servir=False),
              m.deposer("e0", "Autre.miz", corps, servir=False), m.deposer("e1", "Liste.miz", miz("liste"), servir=False), m.deposer("e2", "Autre.miz", corps, remplacer="inconnu", servir=False),
              m.deposer("e3", "Autre.miz", corps, remplacer="l1", servir=False), m.deposer("e4", "Dossier.miz", corps, servir=False),
              m.deposer("m0", "Courante.miz", corps, remplacer="c1", servir=False), m.deposer("m1", "courante.MIZ", corps, remplacer="c1", servir=False),
              m.deposer("m2", "Neuve.miz", corps, remplacer="c1", servir=False),
              m.deposer("a0", "a.miz", corps, inst="DCS.b", servir=False), m.deposer("v0", "a.miz", corps, inst="DCS.c", servir=False), m.deposer("j0", "a.miz", corps, inst="DCS.d", servir=False),
              m.supprimer("s0", "c1"), m.supprimer("s1", "inconnu"), m.supprimer("s2", None), m.supprimer("s3", "l1", inst="DCS.b"), m.supprimer("s4", "l1", inst="DCS.c")]
    tous = ordres + autres
    for debut in (0, 20):          # 30 ordres au plus par passage
        m.srv.poser_ordres(*[{"ordres": tous[i:i + 10]} for i in range(debut, min(debut + 20, len(tous)), 10)])
        m.lancer()
    r = m.r()
    mauvais = {o["id"]: r.get(o["id"]) for o in ordres if r.get(o["id"]) != ("refuse", "nom refus\u00e9")}
    ajoute("depot : les noms refuses", "separateur, caractere interdit, nom reserve, point ou espace au bout, pas .miz, plus de 100 : « nom refuse »", mauvais or f"{len(noms)} noms", not mauvais)
    pret = ("refuse", "pas pr\u00eat : attend la prochaine mission")
    encours, introuvable = ("refuse", "mission en cours"), ("refuse", "mission introuvable")
    attendu = {"o0": REFUS_FICHIER, "o1": REFUS_FICHIER, "o2": REFUS_FICHIER, "e0": EXISTE, "e1": EXISTE, "e2": EXISTE, "e3": EXISTE, "e4": EXISTE, "m0": encours, "m1": encours, "m2": encours,
               "a0": ("refuse", "DCS arr\u00eat\u00e9"), "v0": pret, "j0": ("refuse", "dossier Missions non pris en charge"), "s0": encours, "s1": introuvable, "s2": introuvable,
               "s3": ("refuse", "DCS arr\u00eat\u00e9"), "s4": pret}
    mauvais = {k: r.get(k) for k, v in attendu.items() if r.get(k) != v}
    ajoute("depot : les refus avant tout telechargement", "taille et somme hors forme, existe deja, mission en cours, DCS arrete, noyau plus ancien, Missions en jonction, mission introuvable",
           mauvais or f"{len(attendu)} ordres", not mauvais)
    ajoute("depot : refuse, rien ne bouge", "aucun GET, aucun fichier ni ordre, la mission en cours intacte",
           f"{len(m.gets())} GET ; jonction {sorted(os.listdir(ailleurs))} ; provisoires {m.provisoires()} ; rien en attente {m.suivi_vide()}",
           not m.gets() and lu(courante) == miz("courante") and not os.listdir(ailleurs) and not m.provisoires() and m.suivi_vide())
    m.arreter()
    m = Depot(depot={"PlaceFacteur": 1000000000000})
    m.faux_hook()
    m.srv.poser_ordres({"ordres": [m.deposer("p0", "a.miz", miz("a"), servir=False)]})
    m.lancer()
    ajoute("depot : place insuffisante", "« place insuffisante », aucun GET", m.r(), m.r() == {"p0": ("refuse", "place insuffisante")} and not m.gets())
    m.arreter()


def porte_depot_echecs():
    m = Depot(canal={"FinS": 30, "ReseauFinS": 34, "PostFinS": 36, "DelaiGetS": 4, "MajMaxS": 20}, depot={"Essais": 1})
    m.faux_hook()
    bon = miz("bon")
    ordres = [m.deposer("sha", "a1.miz", bon, sha="0" * 64), m.deposer("court", "a2.miz", bon, octets=len(bon) + 1), m.deposer("long", "a3.miz", bon, octets=len(bon) - 1),
              m.deposer("sans", "a4.miz", bon, sans_longueur=True), m.deposer("redir", "a5.miz", bon, code=302, location=m.srv.racine + "/ailleurs"),
              m.deposer("absent", "a6.miz", bon, servir=False), m.deposer("pas-zip", "a7.miz", b"pas une archive du tout"), m.deposer("sans-mission", "a8.miz", miz("x", entree="autre")),
              m.deposer("sous", "a9.miz", miz("x", entree="dossier/mission")), m.deposer("un", "b1.miz", b"x")]
    m.srv.servir("/ailleurs", bon)
    m.srv.poser_ordres({"ordres": ordres})
    m.lancer()
    r = m.r()
    attendu = {"sha": REFUS_FICHIER, "court": REFUS_FICHIER, "long": REFUS_FICHIER, "sans": REFUS_FICHIER, "redir": NON_RECU, "absent": NON_RECU, "pas-zip": REFUS_FICHIER,
               "sans-mission": REFUS_FICHIER, "sous": REFUS_FICHIER, "un": REFUS_FICHIER}
    mauvais = {k: r.get(k) for k, v in attendu.items() if r.get(k) != v}
    ajoute("depot : ce qui est recu est verifie avant d'etre pose", "somme, taille, Content-Length manquant, pas une archive, sans « mission » a la racine, 1 octet : « fichier refuse » ; redirection, 404 : « fichier non recu »",
           mauvais or f"{len(attendu)} cas", not mauvais)
    ajoute("depot : redirection jamais suivie, rien de pose", "aucun GET de la cible ; Missions vide", f"{len(m.srv.requetes('GET', '/ailleurs'))} ; {os.listdir(m.chemin('DCS.a', 'Missions')) if os.path.isdir(m.chemin('DCS.a', 'Missions')) else []}",
           not m.srv.requetes("GET", "/ailleurs") and not any(os.path.isfile(m.miz_de(o["nom"])) for o in ordres) and not m.provisoires() and m.suivi_vide())
    m.arreter()


def porte_depot_coupure():
    m = Depot(canal={"FinS": 8, "ReseauFinS": 10, "PostFinS": 12, "DelaiGetS": 3, "MajMaxS": 4})
    m.dcs()
    corps = miz("coupe", bourrage=200000)
    m.srv.poser_ordres({"ordres": [m.deposer("c1", "Coupe.miz", corps, coupe_a=50000)]})
    m.lancer()
    avant = (m.r(), m.provisoires(), len(m.gets()))
    m.servir("c1", corps)
    m.passes(["c1"], 2)
    ajoute("depot : coupe au milieu, puis repris", "un seul essai dans le passage, provisoire efface, aucun resultat ; au suivant, depuis zero : « mission ajoutee »",
           f"avant {avant} ; {m.r()} ; {len(m.gets())} GET", avant == ({}, [], 1) and m.r() == {"c1": ("fait", AJOUTEE)} and len(m.gets()) == 2 and lu(m.miz_de("Coupe.miz")) == corps)
    m.srv.poser_ordres({"ordres": [m.deposer("c3", "Trois.miz", corps, coupe_a=50000)]})
    for _ in range(4):
        m.lancer()
    ajoute("depot : trois essais, puis « echec »", "trois GET, « fichier non recu », rien de pose", f"{m.r().get('c3')} ; {len(m.gets('c3'))} GET",
           m.r().get("c3") == NON_RECU and len(m.gets("c3")) == 3 and not os.path.exists(m.miz_de("Trois.miz")) and not m.provisoires() and m.suivi_vide())
    m.srv.poser_ordres({"ordres": [m.deposer("muet", "Muet.miz", corps, lent=8)]})
    t0 = time.monotonic()
    m.lancer()
    ajoute("depot : plus un octet (30 s en vrai, 3 s ici)", "coupe, provisoire efface, aucun resultat a ce passage", f"{m.r().get('muet')} ; {m.provisoires()} ; {time.monotonic() - t0:.0f} s",
           m.r().get("muet") is None and not m.provisoires() and len(m.gets("muet")) == 1)
    m.arreter()
    m = Depot(canal={"FinS": 8, "ReseauFinS": 10, "PostFinS": 12, "DelaiGetS": 3, "MajMaxS": 4}, depot={"TotalS": 6, "SansOctetS": 60})
    m.faux_hook()
    m.srv.poser_ordres({"ordres": [m.deposer("t1", "Tard.miz", corps, lent=20)]})
    m.passes(["t1"], 3)
    ajoute("depot : 15 min en tout (6 s ici)", "au-dela : « echec » « fichier non recu », rien de pose", f"{m.r()}", m.r() == {"t1": NON_RECU} and not m.provisoires() and not os.path.exists(m.miz_de("Tard.miz")))
    m.arreter()
    m = Depot(canal={"FinS": 8, "ReseauFinS": 10, "PostFinS": 12, "DelaiGetS": 3, "MajMaxS": 4}, depot={"ResteMinS": 60})
    m.faux_hook()
    m.srv.poser_ordres({"ordres": [m.deposer("f1", "Fin.miz", corps)]})
    m.lancer()
    ajoute("depot : moins de 60 s de canal", "aucun telechargement ne commence, l'ordre attend", f"{len(m.gets())} GET ; {m.r()}", not m.gets() and not m.r() and os.path.exists(m.cmd("DCS.a", "depot.txt")))
    m.arreter()


def porte_depot_tue():
    m = Depot()
    m.dcs()
    corps = miz("tue", bourrage=200000)
    m.srv.poser_ordres({"ordres": [m.deposer("k0", "Tue.miz", corps, lent=30)]})
    p = m.lancer_async()
    assert attendre(lambda: m.provisoires() and os.path.getsize(m.miz_de(m.provisoires()[0])) > 0), "pas de telechargement"
    p.kill()
    p.wait()
    reste = m.provisoires()
    m.servir("k0", corps)
    m.passes(["k0"], 2)
    ajoute("depot : passage tue en plein telechargement", "le provisoire reste, le passage suivant l'efface et reprend : « mission ajoutee » une fois", f"reste {reste} ; {m.resultats()} ; {m.provisoires()}",
           len(reste) == 1 and m.resultats() == [("k0", "fait", AJOUTEE)] and not m.provisoires() and lu(m.miz_de("Tue.miz")) == corps)
    m.arreter()

    # un passage coupe a chaque pas : les fichiers du dossier commande tels qu'il les a laisses, puis un passage
    m = Depot(canal={"FinS": 16, "ReseauFinS": 18, "PostFinS": 20, "DelaiGetS": 3, "MajMaxS": 8})
    A, B = miz("ancien"), miz("nouveau")
    k2 = m.poser("K2.miz", B)
    k3 = m.poser("K3.miz", B)
    k4 = m.poser("K4.miz", B)
    k6 = m.poser("K6.miz", A)
    k7 = m.poser("K7.miz", A)
    vieux = m.poser("ReadyRoom-corbeille/%s_K5.miz.corbeille" % datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"), A)
    k5 = m.miz_de("K5.miz")
    m.liste_txt([k4, k5])          # k7 « a ranger » : deja retiree de la liste
    m.dcs()
    ids = m.ids()
    m.poser("ReadyRoom-k1.rrdepot", B)
    m.poser("ReadyRoom-k5.rrdepot", B)
    m.poser("ReadyRoom-k8.rrdepot", B[:40])
    m.servir("k8", B)

    def ligne(i, genre, etat, nom="", remplacer="", chemin="", extra="", essais=0):
        return "\t".join(["RRDEPOT", "1", i, genre, etat, str(essais), iso(-30), iso(-30), nom, str(len(B)) if nom else "0", hashlib.sha256(B).hexdigest() if nom else "",
                          remplacer, chemin, extra, "", "", "fin"]) + "\n"

    d, s = "mission-deposer", "mission-supprimer"
    lignes_ = [ligne("k1", d, "recu", "K1.miz", chemin=m.miz_de("K1.miz"), essais=1), ligne("k2", d, "recu", "K2.miz", chemin=k2, essais=1),
               ligne("k3", d, "ajout", "K3.miz", chemin=k3), ligne("k4", d, "ajout", "K4.miz", chemin=k4),
               ligne("k5", d, "remplacer", "K5.miz", remplacer=ids[k5], chemin=k5, extra=vieux), ligne("k6", s, "retrait", chemin=k6), ligne("k7", s, "ranger", chemin=k7),
               ligne("k8", d, "attente", "K8.miz", chemin=m.miz_de("K8.miz"), essais=1)]
    idents = ["k1", "k2", "k3", "k4", "k5", "k6", "k7", "k8", "k9", "k10"]
    types = {i: (s if i in ("k6", "k7", "k10") else d) for i in idents}
    ecrire(m.cmd("DCS.a", "suivi.txt"), "".join("\t".join(["RRSUIVI", "1", i, types[i], iso(-30), "", "", "", "", "", "fin"]) + "\n" for i in idents).encode("utf-8"))
    ecrire(m.cmd("DCS.a", "depot.txt"), "".join(lignes_).encode("utf-8"))
    m.passes(idents, 3)
    r = m.r()
    attendu = {"k1": ("fait", AJOUTEE), "k2": ("fait", AJOUTEE), "k3": ("echec", "DCS n'a pas r\u00e9pondu"), "k4": ("fait", AJOUTEE), "k5": ("fait", REMPLACEE), "k6": ("fait", GARDEE),
               "k7": ("fait", SUPPRIMEE), "k8": ("fait", AJOUTEE), "k9": NON_RECU, "k10": ("echec", "DCS n'a pas r\u00e9pondu")}
    mauvais = {k: r.get(k) for k, v in attendu.items() if r.get(k) != v}
    ajoute("depot : un passage coupe a chaque pas se conclut au suivant",
           "recu, deja pose, ajout sans ordre (dans la liste ou non), remplacement a moitie, retrait sans ordre, a ranger, telechargement a moitie, suivi sans ligne : un resultat chacun",
           mauvais or "10 pas", not mauvais and len(m.resultats()) == 10)
    etat = {"k1": lu(m.miz_de("K1.miz")) == B, "k2": lu(k2) == B, "k3 neuf hors liste efface": not os.path.exists(k3), "k4": lu(k4) == B, "k5 remplace": lu(k5) == B,
            "k5 ancien en corbeille": [lu(m.miz_de("ReadyRoom-corbeille/" + f)) for f in m.corbeille() if f.endswith("_K5.miz.corbeille")] == [A], "k6 garde": lu(k6) == A,
            "k7 range": not os.path.exists(k7) and [f for f in m.corbeille() if f.endswith("_K7.miz.corbeille") and re.fullmatch(TRASH, f)] != [], "aucun provisoire": not m.provisoires(), "rien en attente": m.suivi_vide()}
    ajoute("depot : apres les pas coupes, rien de perdu ni de neuf hors de la liste", "les fichiers attendus, aucun provisoire", [k for k, v in etat.items() if not v] or "conforme", all(etat.values()))
    m.arreter()


def porte_depot_annuler():
    m = Depot(canal={"FinS": 22, "ReseauFinS": 26, "PostFinS": 28, "DelaiGetS": 4, "MajMaxS": 15}, depot={"SansOctetS": 30})
    m.dcs(joueurs=1)
    m.srv.poser_ordres({"statut": 204, "retard": 0.5})
    p = m.lancer_async()
    d = m.depuis()
    corps = miz("lent", bourrage=100000)
    m.srv.poser_ordres({"ordres": [m.ordre("pa", "mission-pause", depuis=d, preavis_s=30)]},
                       {"retard": 2, "ordres": [m.deposer("dl", "Lent.miz", corps, lent=6)]},
                       {"retard": 2, "ordres": [m.ordre("x1", "mission-annuler", annule="dl"), m.ordre("x2", "mission-annuler", annule="pa")]})
    assert attendre(lambda: m.resultats("x2"), 20), "pas d'annulation"
    pendant = bool(m.provisoires()) and not m.resultats("dl")
    m.finir(p)
    m.passes(["dl"], 2)
    r = m.r()
    ajoute("depot : le canal prend et rend les ordres pendant un telechargement", "un preavis s'annule pendant le telechargement ; un depot ne s'annule pas ; puis « mission ajoutee »",
           f"{r} ; annule pendant le telechargement {pendant}",
           pendant and r.get("pa") == ("refuse", "annul\u00e9") and r.get("x2") == ("fait", "annul\u00e9") and r.get("x1") == ("refuse", "rien \u00e0 annuler") and r.get("dl") == ("fait", AJOUTEE))
    m.arreter()


def porte_depot_un_a_la_fois():
    m = Depot(instances=("DCS.a", "DCS.b"))
    m.dcs("DCS.a")
    m.dcs("DCS.b")
    corps = miz("deux", bourrage=100000)
    m.srv.poser_ordres({"ordres": [m.deposer("u1", "Deux.miz", corps, lent=3), m.deposer("u2", "Deux.miz", corps, inst="DCS.b")]})
    m.passes(["u1", "u2"], 2)
    g = m.gets()
    ecart = (g[1]["t"] - g[0]["t"]) if len(g) == 2 else None
    ajoute("depot : un telechargement a la fois, toutes instances", "le second GET apres la fin du premier (3 s), les deux « mission ajoutee »", f"{ecart} s ; {m.r()}",
           ecart is not None and ecart > 2.8 and m.r() == {"u1": ("fait", AJOUTEE), "u2": ("fait", AJOUTEE)} and lu(m.miz_de("Deux.miz", "DCS.b")) == corps)
    m.arreter()


def porte_depot_decochee():
    m = Depot(depot={"SansOctetS": 30})
    corbeille = m.poser("ReadyRoom-corbeille/%s_recent.miz.corbeille" % datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S"), b"v")
    m.dcs()
    m.srv.poser_ordres({"ordres": [m.deposer("off", "Off.miz", miz("off", bourrage=100000), lent=20)]})
    p = m.lancer_async()
    assert attendre(lambda: bool(m.provisoires())), "pas de telechargement"
    m.cfg["pilotage_serveur"] = False
    m.ecrire_cfg()
    m.finir(p)
    ajoute("depot : case decochee en plein telechargement", "arrete, provisoire efface, « refuse sur le serveur », rien de pose ; la corbeille reste",
           f"{m.r()} ; {m.provisoires()} ; {os.path.exists(corbeille)}",
           m.r() == {"off": ("refuse", "refus\u00e9 sur le serveur")} and not m.provisoires() and not os.path.exists(m.miz_de("Off.miz")) and os.path.exists(corbeille))
    m.arreter()


def porte_suppression():
    m = Depot(instances=("DCS.a", "DCS.b"), canal={"FinS": 30, "ReseauFinS": 34, "PostFinS": 36, "DelaiGetS": 4, "MajMaxS": 20})
    A = miz("a")
    courante = m.poser("Courante.miz", A)
    s1 = m.poser("S1 \u00e9t\u00e9.miz", A)
    s2 = m.poser("S2.miz", A)
    s3 = m.poser("S3.miz", A)
    sous = m.poser("campagne/S4.miz", A)
    m.liste_txt(["tete " + courante, s1, s2, s3, sous])
    m.liste_txt([s2], "DCS.b")
    # un autre serveur sans agent dont le serverSettings.lua porte S3
    ecrire(os.path.join(m.saved, "DCS.sans_agent", "Config", "serverSettings.lua"), ('cfg = {\n  missionList = {\n    [1] = "%s",\n  },\n}\n' % s3).encode("utf-8"))
    m.dcs("DCS.a")
    m.dcs("DCS.b")
    ids = m.ids()
    dehors = m.chemin("DCS.a", "miz", "Charlie.miz")
    depart = m.chemin("DCS.a", "miz", "Alpha.miz")          # la premiere des reglages du serveur
    cas = [("x0", courante), ("x1", s1), ("x2", s2), ("x3", s3), ("x4", sous), ("x5", dehors), ("x6", depart)]
    m.srv.poser_ordres(*[{"retard": 2, "ordres": [m.supprimer(i, ids[c])]} for i, c in cas])
    m.passes([i for i, _ in cas], 2)
    r = m.r()
    attendu = {"x0": ("refuse", "mission en cours"), "x1": ("fait", SUPPRIMEE), "x2": ("fait", GARDEE), "x3": ("fait", GARDEE), "x4": ("fait", SUPPRIMEE), "x5": ("fait", GARDEE),
               "x6": ("refuse", "mission de d\u00e9part du serveur")}
    mauvais = {k: r.get(k) for k, v in attendu.items() if r.get(k) != v}
    ajoute("suppression : en cours, rangee, tenue par une autre instance, hors de Missions",
           "en cours : refusee ; dans Missions (sous-dossier compris) : « mission supprimee » ; liste d'une autre instance (chemins.txt ou serverSettings.lua) ou hors de Missions : « fichier garde »",
           mauvais or "7 cas", not mauvais)
    c = m.corbeille()
    ajoute("suppression : la corbeille", "<AAAAMMJJ-HHMMSS>_<nom>.miz.corbeille, aucun .miz ; les fichiers gardes a leur place, la mission en cours intacte", c,
           len(c) == 2 and all(re.fullmatch(TRASH, f) for f in c) and not any(f.lower().endswith(".miz") for f in c) and c[0][16:] != c[1][16:] and not os.path.exists(s1) and not os.path.exists(sous)
           and all(lu(x) == A for x in (courante, s2, s3)) and lu(dehors) == b"miz" and m.suivi_vide())
    notes = lambda: {l.split("\t")[3]: l.split("\t")[4] for l in open(m.cmd("DCS.a", "liste.txt"), encoding="utf-8").read().splitlines()}
    attendu_notes = {s1: "corbeille", sous: "corbeille", s2: "reste", s3: "reste", dehors: "reste"}
    attendre(lambda: notes() == attendu_notes, 6)
    ajoute("suppression : le hook sait ou chaque fichier a fini", "corbeille pour les fichiers ranges, reste en place pour les autres ; parti.txt pris",
           {os.path.basename(k): v for k, v in notes().items()}, notes() == attendu_notes and not os.path.exists(m.cmd("DCS.a", "parti.txt")))
    restants = m.ids()
    ajoute("suppression : retirees de la liste de DCS", "il ne reste que la mission en cours et celles de la doublure", sorted(os.path.basename(k) for k in restants),
           courante in restants and not any(x in restants for x in (s1, s2, s3, sous, dehors)))
    m.arreter()
    # tenu par Windows : la doublure du deplacement refuse
    m = Depot(doublure="\nfunction Move-DepFichier { param([string]$Source, [string]$Cible) throw (New-Object System.IO.IOException('tenu')) }\n")
    s1 = m.poser("S1.miz", A)
    m.liste_txt([s1])
    m.dcs()
    m.srv.poser_ordres({"ordres": [m.supprimer("w1", m.ids()[s1])]})
    m.passes(["w1"], 2)
    ajoute("suppression : fichier tenu (doublure)", "retiree de la liste, fichier garde a sa place", f"{m.r()} ; {m.corbeille()}", m.r() == {"w1": ("fait", GARDEE)} and lu(s1) == A and not m.corbeille())
    m.arreter()


def porte_remplacer():
    A, B = miz("ancien"), miz("nouveau", bourrage=50000)
    for doublure, attendu, nom in (("", ("fait", REMPLACEE), "en un geste"),
                                   ("\nfunction Switch-DepFichier { param([string]$Neuf, [string]$Cible, [string]$Ancien) throw (New-Object System.IO.IOException('tenu')) }\n",
                                    ("echec", "fichier tenu par DCS"), "fichier tenu (doublure)")):
        m = Depot(doublure=doublure)
        s1 = m.poser("S1.miz", A)
        m.liste_txt([s1])
        m.dcs()
        ids = m.ids()
        m.srv.poser_ordres({"ordres": [m.deposer("rp", "S1.miz", B, remplacer=ids[s1])]})
        m.passes(["rp"], 2)
        c = m.corbeille()
        fait = attendu[0] == "fait"
        ajoute("depot : remplacer, " + nom, "le neuf a la place, l'ancien en corbeille, la liste inchangee" if fait else "« echec » « fichier tenu par DCS », rien ne bouge",
               f"{m.r()} ; {c}",
               m.r() == {"rp": attendu} and lu(s1) == (B if fait else A) and ([lu(m.miz_de("ReadyRoom-corbeille/" + f)) for f in c] == ([A] if fait else []))
               and m.ids() == ids and not m.provisoires() and m.suivi_vide())
        m.arreter()


def porte_relance():
    m = Depot()
    A = miz("a")
    s1 = m.poser("S1.miz", A)
    m.liste_txt([s1])          # ce que les reglages du serveur portent a chaque lancement
    m.dcs()
    m.srv.poser_ordres({"ordres": [m.supprimer("r1", m.ids()[s1])]}, {"retard": 2, "ordres": [m.deposer("r2", "Neuve.miz", miz("n"))]})
    m.passes(["r1", "r2"], 2)
    avant = m.r()

    def noms():
        return sorted(os.path.basename(k) for k in m.ids())

    m.arreter_dcs()
    os.remove(m.cmd("DCS.a", "chemins.txt"))
    m.dcs()
    attendu = sorted(["Alpha.miz", "Bravo \u00c9t\u00e9.miz", "Charlie.miz", "Neuve.miz"])
    ok = attendre(lambda: os.path.exists(m.cmd("DCS.a", "chemins.txt")) and noms() == attendu, 10)
    ajoute("relance de DCS : la liste se refait", "le depot revient, la mission supprimee ne revient pas", f"{avant} ; {noms()}",
           avant == {"r1": ("fait", SUPPRIMEE), "r2": ("fait", AJOUTEE)} and ok)
    for cas, contenu in (("illisible", b"{ pas du json"), ("decochee", None)):
        if contenu is None:
            m.cfg["pilotage_serveur"] = False
            m.ecrire_cfg()
        else:
            ecrire(os.path.join(m.dir_envoi, "readyroom_envoi.json"), contenu)
        m.lancer()
        reste = os.path.exists(m.cmd("DCS.a", "liste.txt"))
        if contenu is not None:
            ajoute("configuration illisible : liste.txt reste", "comme regle.txt", reste, reste)
            m.ecrire_cfg()
        else:
            ajoute("case decochee : liste.txt part avec le dossier", "plus de liste.txt ni de dossier commande ; les fichiers restent ou ils sont", f"{reste} ; {os.path.exists(m.cmd('DCS.a'))} ; {m.corbeille()}",
                   not reste and not os.path.exists(m.cmd("DCS.a")) and len(m.corbeille()) == 1 and os.path.isfile(m.miz_de("Neuve.miz")))
    m.arreter()


def porte_corbeille():
    m = Depot()
    def nom(j, n):
        d = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=j)
        return "ReadyRoom-corbeille/%s_%s" % (d.strftime("%Y%m%d-%H%M%S"), n)
    gardes = [nom(29, "recent.miz.corbeille"), nom(31, "majuscule.MIZ.corbeille"), nom(31, "sans_suffixe.miz"), "ReadyRoom-corbeille/ancien.miz.corbeille", "ReadyRoom-corbeille/notes.txt",
              "ReadyRoom-corbeille/20200101-000000_x.miz.corbeille.bak", "ReadyRoom-corbeille/20200101-000000_dossier.miz.corbeille/dedans.miz",
              "ReadyRoom-corbeille/sous/20200101-000000_dessous.miz.corbeille", "20200101-000000_hors.miz.corbeille"]
    partent = [nom(31, "vieux.miz.corbeille"), nom(400, "tres vieux_2.miz.corbeille")]
    for f in gardes + partent:
        m.poser(f, b"x")
    m.faux_hook()
    m.lancer()
    mauvais = [f for f in gardes if not os.path.exists(m.miz_de(f))] + [f for f in partent if os.path.exists(m.miz_de(f))]
    ajoute("corbeille : 30 jours", "a 29 jours garde, a 31 efface ; tout ce qui n'a pas la forme exacte reste, jamais un dossier", mauvais or f"{len(partent)} effaces, {len(gardes)} gardes", not mauvais)
    m.arreter()



def porte_bot():
    # DCSServerBot pose sur l'instance : supprimer est refuse sans geste ; deposer et remplacer restent permis
    m = Depot()
    A, B = miz("a"), miz("b")
    m.poser("Courante.miz", A)
    s1 = m.poser("S1.miz", A)
    ecrire(m.chemin("DCS.a", "Scripts", "Hooks", "DCSServerBotGameGui.lua"), b"-- bot\n")
    m.liste_txt([s1])
    m.dcs("DCS.a")
    ids = m.ids()
    m.srv.poser_ordres({"retard": 2, "ordres": [m.supprimer("b1", ids[s1])]})
    m.passes(["b1"], 2)
    ajoute("DCSServerBot pose : supprimer", "« refuse » « liste geree par DCSServerBot » ; aucun geste, aucun fichier deplace, rien de note", f"{m.r()} ; {m.corbeille()}",
           m.r() == {"b1": ("refuse", "liste g\u00e9r\u00e9e par DCSServerBot")} and lu(s1) == A and not m.corbeille() and s1 in m.ids() and not os.path.exists(m.cmd("DCS.a", "liste.txt")))
    m.srv.poser_ordres({"retard": 2, "ordres": [m.deposer("b2", "Neuve.miz", B)]}, {"retard": 2, "ordres": [m.deposer("b3", "S1.miz", B, remplacer=ids[s1])]})
    m.passes(["b2", "b3"], 2)
    r = m.r()
    ajoute("DCSServerBot pose : deposer et remplacer", "« mission ajoutee » et « mission remplacee » ; l'ancien a la corbeille sans .miz", f"{r} ; {m.corbeille()}",
           r.get("b2", ("",))[0] == "fait" and r.get("b3", ("",))[0] == "fait" and lu(m.miz_de("Neuve.miz")) == B and lu(s1) == B
           and len(m.corbeille()) == 1 and m.corbeille()[0].endswith("_S1.miz.corbeille"))
    m.arreter()


def porte_bot_originaux():
    # DCSServerBot garde un original sous ce nom : ni depose ni remplace ; la Ready Room sait que le bot est la
    hook_bot = ("Scripts", "Hooks", "DCSServerBotGameGui.lua")
    A, B = miz("a"), miz("b")
    refus = ("refuse", "mission g\u00e9r\u00e9e par DCSServerBot")
    for pose in (True, False):
        m = Depot()
        m.poser("Courante.miz", A)
        s1 = m.poser("S1.miz", A)
        gardes = [m.poser(".dcssb/S1.miz.orig", A), m.poser(".dcssb/S1.miz", B), m.poser(".dcssb/Orig.miz.orig", A), m.poser(".dcssb/Copie.miz", A)]
        if pose:
            ecrire(m.chemin("DCS.a", *hook_bot), b"-- bot\n")
        m.liste_txt([s1])
        m.dcs("DCS.a")
        ids = m.ids()
        avant = [lu(f) for f in gardes]
        ordres = [("o1", "Orig.miz", None), ("o2", "Copie.miz", None), ("o3", "S1.miz", ids[s1]), ("o4", "Neuve.miz", None)]
        m.srv.poser_ordres(*[{"retard": 2, "ordres": [m.deposer(i, n, B, remplacer=r)]} for i, n, r in ordres])
        m.passes([i for i, _, _ in ordres], 3)
        r = m.r()
        intact = [lu(f) for f in gardes] == avant and sorted(os.listdir(m.miz_de(".dcssb"))) == sorted(os.path.basename(f) for f in gardes)
        if pose:
            ajoute("DCSServerBot pose, original ou copie : deposer et remplacer", "« refuse » « mission geree par DCSServerBot », aucun telechargement ; sans l'un ni l'autre : depose ; .dcssb intact",
                   f"{r} ; GET {[len(m.gets(i)) for i, _, _ in ordres]}",
                   all(r.get(i) == refus and not m.gets(i) for i in ("o1", "o2", "o3")) and r.get("o4", ("",))[0] == "fait" and lu(s1) == A and not os.path.exists(m.miz_de("Orig.miz")) and intact)
        else:
            ajoute("sans DCSServerBot, .dcssb present : rien ne change", "tout se depose et se remplace", f"{r}",
                   all(r.get(i, ("",))[0] == "fait" for i, _, _ in ordres) and lu(s1) == B and intact)
        corps = [x["json"] for x in m.srv.requetes("POST", MISSIONS)]
        cles = ["format", "instance", "en_cours", "tronquee"] + (["gestionnaire"] if pose else []) + ["missions"]
        ajoute("liste envoyee : gestionnaire " + ("present" if pose else "absent"), "cles " + ",".join(cles), [list(c) for c in corps][:1],
               bool(corps) and all(list(c) == cles and c.get("gestionnaire") == ("dcsserverbot" if pose else None) for c in corps))
        m.arreter()

    # l'original apparait pendant le telechargement : revu a la pose ; le bot apparait en cours de passage : la liste repart avec la cle
    m = Depot()
    m.poser("Courante.miz", A)
    m.dcs("DCS.a")
    m.srv.poser_ordres({"retard": 0.5, "ordres": [m.deposer("p1", "Tard.miz", miz("t", bourrage=200000), lent=1.5)]})
    p = m.lancer_async()
    assert attendre(lambda: m.provisoires() and os.path.getsize(m.miz_de(m.provisoires()[0])) > 0), "pas de telechargement"
    n = len(m.srv.requetes("POST", MISSIONS))
    ecrire(m.chemin("DCS.a", *hook_bot), b"-- bot\n")
    m.poser(".dcssb/Tard.miz.orig", A)
    m.finir(p)
    m.passes(["p1"], 2)
    corps = [x["json"] for x in m.srv.requetes("POST", MISSIONS)]
    ajoute("original apparu pendant le telechargement : revu a la pose", "« refuse », provisoire efface, rien de pose", f"{m.r()} ; {m.provisoires()}",
           m.r() == {"p1": refus} and not m.provisoires() and not os.path.exists(m.miz_de("Tard.miz")))
    ajoute("DCSServerBot apparu en cours de passage : la liste repart avec gestionnaire", "un envoi sans la cle, puis un avec, liste inchangee", [c.get("gestionnaire") for c in corps],
           n >= 1 and corps[0].get("gestionnaire") is None and corps[-1].get("gestionnaire") == "dcsserverbot")
    m.arreter()


def porte_hors_mission():
    # DCS charge une mission, aucune ne tourne : son fichier ne se remplace ni ne se supprime
    for cas, charge, geste in (("remplacer pendant que DCS charge la suivante", "B", "remplacer"), ("supprimer pendant que DCS recharge la meme", "A", "supprimer")):
        m = Depot()
        A, B, NEUF = miz("a"), miz("b"), miz("neuf")
        f = {"A": m.poser("A.miz", A), "B": m.poser("B.miz", B)}
        m.liste_txt(["tete " + f["A"], f["B"]])          # A tourne
        m.dcs()
        ids = m.ids()

        def tete(n):
            try:
                return open(m.cmd("DCS.a", n), encoding="utf-8").readline().split("\t")
            except (OSError, IndexError):
                return [""] * 5

        ecrire(m.chemin("DCS.a", "banc.txt"), ("charge " + f[charge]).encode("utf-8"))
        vu = attendre(lambda: tete("missions.txt")[2:3] == [""] and tete("chemins.txt")[3:4] == [f[charge]], 8)
        o = m.deposer("x1", "B.miz", NEUF, remplacer=ids[f["B"]]) if geste == "remplacer" else m.supprimer("x1", ids[f[charge]])
        m.srv.poser_ordres({"retard": 0.5, "ordres": [o]})
        m.passes(["x1"], 1)
        intact = lu(f["A"]) == A and lu(f["B"]) == B and not m.corbeille()
        ajoute("hors mission : " + cas + "", "chemins.txt dit le fichier qui se charge ; « refuse » « mission en cours », rien ne bouge", f"{vu} ; {m.r()} ; {m.corbeille()}",
               vu and m.r() == {"x1": ("refuse", "mission en cours")} and intact)
        m.arreter()


def porte_ecritures_sans_trou():
    # un passage tue entre l'effacement et le renommage d'une ecriture : depot.txt, suivi.txt et parti.txt n'en passent pas par la
    double = r'''
function Write-PilFichier {
    param([string]$Dossier, [string]$Nom, [string]$Texte)
    $dest = [System.IO.Path]::Combine($Dossier, $Nom); $tmp = $dest + '.tmp'
    [System.IO.File]::WriteAllText($tmp, $Texte, $script:PilUtf8)
    if ([System.IO.File]::Exists($dest)) {
        [System.IO.File]::Delete($dest)
        if (@('suivi.txt', 'depot.txt', 'parti.txt') -ccontains $Nom) { [Environment]::Exit(9) }
    }
    [System.IO.File]::Move($tmp, $dest)
}
'''
    for genre in ("deposer", "supprimer"):
        m = Depot()
        with open(os.path.join(m.paquet, "envoi", "readyroom_pilotage.ps1"), "a", encoding="ascii") as f:
            f.write(double)
        A = miz("a")
        s1 = m.poser("S1.miz", A)
        m.liste_txt([s1])
        m.dcs()
        ids = m.ids()
        o = m.deposer("x1", "N.miz", A) if genre == "deposer" else m.supprimer("x1", ids[s1])
        m.srv.poser_ordres({"retard": 0.3, "ordres": [o]})
        codes = [m.lancer() or m.rc]
        for _ in range(2):
            if (not m.resultats()) or codes[-1]:
                codes.append(m.lancer() or m.rc)
        attendu = ("fait", AJOUTEE if genre == "deposer" else SUPPRIMEE)
        ajoute("suivi, depot et parti sans instant sans fichier : " + genre + "", "aucune ecriture par effacement puis renommage : aucun passage coupe, un resultat, l'ordre abouti", f"codes {codes} ; {m.resultats()}",
               not any(codes) and m.resultats() == [("x1",) + attendu])
        m.arreter()


def porte_liste_relue():
    # la liste de cette instance porte encore le fichier et DCS tourne : il ne part pas a la corbeille et ne s'efface pas
    m = Depot(canal={"FinS": 16, "ReseauFinS": 18, "PostFinS": 20, "DelaiGetS": 3, "MajMaxS": 8})
    A, B = miz("ancien"), miz("nouveau")
    r1 = m.poser("Rangee.miz", A)
    n1 = m.poser("N1.miz", B)
    m.faux_hook(missions=[("0000000000000001", r1), ("0000000000000002", n1)])

    def ligne(i, genre, etat, nom="", chemin=""):
        return "\t".join(["RRDEPOT", "1", i, genre, etat, "1", iso(-1000), iso(-30), nom, str(len(B)) if nom else "0", hashlib.sha256(B).hexdigest() if nom else "",
                          "", chemin, "", "", "", "fin"]) + "\n"

    d, s = "mission-deposer", "mission-supprimer"
    ecrire(m.cmd("DCS.a", "suivi.txt"), "".join("\t".join(["RRSUIVI", "1", i, g, iso(-30), "", "", "", "", "", "fin"]) + "\n" for i, g in (("r1", s), ("n1", d))).encode("utf-8"))
    ecrire(m.cmd("DCS.a", "depot.txt"), (ligne("r1", s, "ranger", chemin=r1) + ligne("n1", d, "recu", "N1.miz", chemin=n1)).encode("utf-8"))
    m.passes(["r1", "n1"], 2)
    r = m.r()
    ajoute("la liste de l'instance relue avant de ranger ou d'effacer", "DCS tourne et la mission y est : « fichier garde » ; le fichier neuf pose reste",
           f"{r} ; {m.corbeille()} ; {os.path.exists(n1)}",
           r.get("r1") == ("fait", GARDEE) and lu(r1) == A and not m.corbeille() and os.path.exists(n1) and lu(n1) == B and r.get("n1", ("",))[0] == "echec")
    m.arreter()


try:
    Monde.requete_de_tout = lambda self, ident: [r for r in self.srv.recus if r["methode"] == "POST" and r["chemin"] == "/api/agent/ordres/" + ident]
    for f in (porte_module, porte_nominale, porte_get_long, porte_deux_passages, porte_cession, porte_deux_instances_et_annulation, porte_refus_sans_hook,
              porte_prise_et_retrait, porte_sans_reponse, porte_liste, porte_case_decochee, porte_course_prise_retrait, porte_decochee_en_plein_passage,
              porte_dossier_garde, porte_cession_suivi, porte_dossier_et_maj, porte_pause_auto_regles, porte_pause_auto_etat, porte_pause_auto_case,
              porte_pause_auto_illisible, porte_pause_auto_ecriture, porte_pause_auto_hook, porte_fin_de_passage,
              porte_depot_module, porte_depot_nominal, porte_depot_taille, porte_depot_refus, porte_depot_echecs, porte_depot_coupure, porte_depot_tue, porte_depot_annuler,
              porte_depot_un_a_la_fois, porte_depot_decochee, porte_suppression, porte_relance, porte_remplacer, porte_corbeille, porte_bot, porte_bot_originaux, porte_hors_mission, porte_ecritures_sans_trou, porte_liste_relue):
        if os.environ.get("RR_PORTES") and f.__name__ not in os.environ["RR_PORTES"].split(","):          # la mise au point : seulement ces portes
            continue
        try:
            f()
        except Exception as e:                       # une porte qui casse est un ecart, les autres continuent
            import traceback
            traceback.print_exc()
            ajoute(f.__name__, "la porte va au bout", repr(e), False)
finally:
    nettoyer()

print("| porte | attendu | mesure | verdict |\n|---|---|---|---|")
for p_, a_, m_, v_ in lignes:
    print(f"| {p_} | {a_} | {m_} | {v_} |")
nb = sum(1 for l in lignes if l[3] != "OK")
print(f"\n{len(lignes) - nb} porte(s) OK, {nb} ecart(s).")
sys.exit(1 if nb else 0)
