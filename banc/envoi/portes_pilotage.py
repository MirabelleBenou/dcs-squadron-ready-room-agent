#!/usr/bin/env python3
"""Banc du pilotage des missions cote agent (1.11.0, pause automatique 1.12.0, depot et suppression de missions 1.13.0) : le vrai script d'envoi contre le faux serveur, et le vrai hook (lua5.1, DCS de doublures,
temps reel : banc/pilotage_reel.lua) de l'autre cote du dossier commande. Les durees sont ramenees a quelques secondes dans les copies des modules.

Usage : python3 -B portes_pilotage.py          (PWSH = chemin de pwsh, par defaut `pwsh` ; lua5.1 dans le PATH)
RR_GROUPE (la CI) : hors portes_arret_*, `pilotage` (avant porte_depot_module) ou `depot` (de porte_depot_module a la fin) ; `arret-1` ou `arret-2` (les portes_arret_*,
une sur deux) ; absente, tout se joue.
RR_PORTES (la mise au point) : seulement ces noms de portes, separes par des virgules ; se cumule avec RR_GROUPE.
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


# ------------------------------------------------------------------ l'arret de la machine (1.14.0) : Windows, le droit, les processus, l'arret et l'horloge sont doubles
ARRET = {"FermetureS": 8, "LibereS": 2, "FaitS": 4, "EnvoiS": 6}
COURT_ARRET = {"FinS": 8, "ReseauFinS": 10, "PostFinS": 14, "DelaiGetS": 3, "MajMaxS": 4}
PREAVIS_T = "pr\u00e9avis"
FAIT_T = "arr\u00eat de Windows demand\u00e9"
REFUS_T = "refus\u00e9 sur le serveur"
TARD_T = "trop tard : redemander"
RIEN_T = "rien \u00e0 annuler"
ANNULE_T = "annul\u00e9"
EPOQUE = 62135596800.0          # les secondes de l'an 1 a 1970 : les Ticks de .NET

# un DCS de doublure : il tient dcs.log (le verrou suit le programme qu'il devient), et il a un numero de processus
TENEUR = """import fcntl, os, sys, time
f = open(sys.argv[1], 'ab')
fcntl.flock(f, fcntl.LOCK_EX)
os.set_inheritable(f.fileno(), True)
if len(sys.argv) > 2:
    os.execvp(sys.argv[2], sys.argv[2:])
time.sleep(200)
"""

DOUBLES_ARRET = r"""
# ---- les doublures du banc : rien n'arrete ni n'interroge la machine du banc
$script:BancDir = '@BANC@'
function Test-ArretWindows { return (-not [System.IO.File]::Exists($script:BancDir + '/pas_windows')) }
function Get-ArretHorloge {
    $u = 0.0
    $c = 0.0
    if ([System.IO.File]::Exists($script:BancDir + '/horloge')) {
        $p = [System.IO.File]::ReadAllText($script:BancDir + '/horloge').Split(' ')
        $u = [double]$p[0]
        $c = [double]$p[1]
    }
    return [pscustomobject]@{ Utc = [DateTime]::UtcNow.AddSeconds($u); Compteur = ([double][System.Diagnostics.Stopwatch]::GetTimestamp() / [double][System.Diagnostics.Stopwatch]::Frequency) + $c }
}
function Invoke-ArretWhoami {
    $f = $script:BancDir + '/whoami'
    if (-not [System.IO.File]::Exists($f)) { return 'SeShutdownPrivilege           Shut down the system           Disabled' }
    $t = [System.IO.File]::ReadAllText($f)
    if ($t -ceq 'ILLISIBLE') { throw 'whoami illisible' }
    return $t
}
function Get-ArretProcessus {
    $f = $script:BancDir + '/procs.json'
    if (-not [System.IO.File]::Exists($f)) { return }
    foreach ($p in (ConvertFrom-Json ([System.IO.File]::ReadAllText($f)))) {
        $s = '/proc/' + $p.Id + '/stat'
        if (-not [System.IO.File]::Exists($s)) { continue }
        $t = [System.IO.File]::ReadAllText($s)
        if ($t.Substring($t.LastIndexOf(')') + 2, 1) -ceq 'Z') { continue }
        [pscustomobject]@{ Id = [int]$p.Id; Ligne = $p.Ligne }
    }
}
function Stop-ArretProcessus {
    param([int]$Id)
    [System.IO.File]::AppendAllText($script:BancDir + '/tues', "$Id`n")
    [System.Diagnostics.Process]::GetProcessById($Id).Kill()
    return $true
}
function Invoke-ArretExtinction {
    $etape = '-'
    $n = Get-ArretChemin
    if ([System.IO.File]::Exists($n)) { $etape = [System.IO.File]::ReadAllText($n).Split([char]9)[3] }
    [System.IO.File]::AppendAllText($script:BancDir + '/arrets', "$etape`n")
    if ([System.IO.File]::Exists($script:BancDir + '/lent')) { Start-Sleep -Seconds 20 }
    $f = $script:BancDir + '/code'
    if ([System.IO.File]::Exists($f)) { return [int][System.IO.File]::ReadAllText($f) }
    return 0
}
"""


class Arret(Monde):
    def __init__(self, instances=("DCS.a",), arret=True, canal=None, regl=None, cfg=None, **kw):
        c = dict(cfg or {})
        if arret is not None:
            c["arret_machine"] = arret
        super().__init__(instances=instances, canal=dict(COURT_ARRET, **(canal or {})), cfg=c, **kw)
        self.banc = os.path.join(self.racine, "banc")
        os.makedirs(self.banc)
        ecrire(os.path.join(self.dir_envoi, "readyroom_arret.ps1"), reduit("readyroom_arret.ps1", "Arret", dict(ARRET, **(regl or {}))) + DOUBLES_ARRET.replace("@BANC@", self.banc).encode("ascii"))
        self.procs = {}

    def poser(self, nom, contenu=""):
        ecrire(os.path.join(self.banc, nom), str(contenu).encode("utf-8"))

    def oter(self, nom):
        f = os.path.join(self.banc, nom)
        if os.path.exists(f):
            os.remove(f)

    def lignes_de(self, nom):
        f = os.path.join(self.banc, nom)
        return open(f, encoding="utf-8").read().split() if os.path.exists(f) else []

    def arrets(self):
        return self.lignes_de("arrets")

    def tues(self):
        return [int(x) for x in self.lignes_de("tues")]

    def noter_procs(self):
        self.poser("procs.json", json.dumps([{"Id": i, "Ligne": l} for i, l in self.procs.items()]))

    def faux_dcs(self, inst="DCS.a", joueurs=0, ligne="w", hook=True, mode=""):
        """Un DCS de ce banc : un processus qui tient dcs.log ; avec son hook (le vrai, en temps reel) ou muet. ligne="w" : "DCS_server.exe -w <instance>"."""
        os.makedirs(self.cmd(inst), exist_ok=True)
        os.makedirs(self.chemin(inst, "Logs", "ReadyRoom", "etat"), exist_ok=True)
        ecrire(self.chemin(inst, "banc.txt"), ("joueurs %d %s" % (joueurs, mode)).encode())
        for f in (self.cmd(inst, "vie.txt"), self.chemin(inst, "Logs", "ReadyRoom", "etat", "etat.txt")):
            if hook and os.path.exists(f):
                os.remove(f)
        suite = ["lua5.1", os.path.join(BANC, "pilotage_reel.lua"), os.path.join(RACINE, "readyroom_agent.lua"), self.chemin(inst)] if hook else []
        p = subprocess.Popen([sys.executable, "-I", "-c", TENEUR, self.chemin(inst, "Logs", "dcs.log")] + suite, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        PROCS.append(p)
        self.hooks[inst] = p
        if hook:
            assert attendre(lambda: os.path.exists(self.cmd(inst, "vie.txt")) and os.path.exists(self.chemin(inst, "Logs", "ReadyRoom", "etat", "etat.txt"))), "le hook ne demarre pas"
        else:
            assert attendre(lambda: tenu(self.chemin(inst, "Logs", "dcs.log"))), "dcs.log libre"
        if ligne == "w":
            ligne = '"C:\\DCS World\\bin\\DCS_server.exe" -w %s' % inst
        self.procs[p.pid] = ligne
        self.noter_procs()
        return p

    def joueurs(self, inst, n, mode=""):
        ecrire(self.chemin(inst, "banc.txt"), ("joueurs %d %s" % (n, mode)).encode())

    def vivant(self, inst="DCS.a"):
        return self.hooks[inst].poll() is None

    def fichier_note(self):
        return os.path.join(self.dir_envoi, "readyroom_envoi.arret")

    def note(self):
        f = self.fichier_note()
        try:
            return open(f, encoding="utf-8").read().rstrip("\n").split("\t")
        except OSError:
            return None

    def poser_note(self, etape, relais="0", ident="n1", age=0, boot=0.0, compteur=0.0, preavis=60, fin=60, recu=None, instances=()):
        """L'ordre note, comme un passage l'a laisse : age du signe de vie (s), ecart de l'instant de demarrage, avance du compteur note."""
        mono = time.clock_gettime(time.CLOCK_MONOTONIC)
        champs = ["RRARRET", "1", ident, etape, iso(fin), "", "%.3f" % (mono - age + compteur), "%.3f" % (time.time() + EPOQUE - mono + boot), iso(-age), str(preavis),
                  iso(-(age if recu is None else recu)), "%.3f" % (mono - (age if recu is None else recu)), relais, "|".join(instances), "fin"]
        ecrire(self.fichier_note(), ("\t".join(champs) + "\n").encode())

    def machine_txt(self, inst="DCS.a"):
        for n in ("machine.txt", "machine.vu"):
            try:
                return open(self.cmd(inst, n), encoding="utf-8").read().rstrip("\n").split("\t")
            except OSError:
                pass
        return None

    def restes(self):
        r = [f for f in os.listdir(self.dir_envoi) if f.startswith("readyroom_envoi.arret")]
        for inst in os.listdir(self.saved):
            r += [inst + "/" + f for f in ("machine.txt", "machine.txt.tmp", "machine.vu") if os.path.exists(self.cmd(inst, f))]
        return r

    def machine(self, ident, preavis=0, texte="", **kw):
        o = {"id": ident, "type": "machine-arreter", "emis": iso(), "preavis_s": preavis, "preavis_texte": texte}
        o.update(kw)
        return o

    def annulation(self, ident, cible):
        return {"id": ident, "type": "machine-annuler", "emis": iso(), "annule": cible}

    def passer(self, *reponses, mode=None):
        if reponses:
            self.srv.poser_ordres(*[r if "statut" in r or "ordres" in r else {"ordres": [r]} for r in reponses])
        t0 = time.monotonic()
        self.lancer(mode)
        self.duree = time.monotonic() - t0
        JOURNAUX.append(self.journal() + "\n" + self.sortie)
        return self.rc

    def rrlog(self, inst, nom, fini=True):
        f = self.chemin(inst, "Logs", "ReadyRoom", nom)
        ecrire(f, ("J\t1\t2\tconnexion\n" + ("F\t9\tfin\n" if fini else "")).encode())
        return f

    def journal_machine(self):
        return [l.split("\t", 3)[3] for l in self.journal().splitlines() if "\tmachine\t" in l]


def tenu(chemin):
    with open(chemin, "ab") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
        return False


def intact(m, inst="DCS.a"):
    """Rien n'a bouge : ni arret, ni processus termine, ni machine.txt, ni ordre note, et DCS tourne."""
    return not m.arrets() and not m.tues() and not m.restes() and (inst not in m.hooks or m.vivant(inst))


def porte_arret_module():
    f = os.path.join(ENVOI, "readyroom_arret.ps1")
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(ici, "analyse_ast.ps1"), f], capture_output=True, timeout=120)
    A = json.loads(r.stdout.decode("utf-8"))
    T = lire(f)
    ps7 = {"TernaryExpressionAst", "PipelineChainAst", "NullConditionalMemberAccessAst", "NullConditionalIndexExpressionAst", "QuestionQuestion", "QuestionDot", "AndAnd", "OrOr", "Question"}
    mauvais = sorted(ps7 & (set(A["types"]) | set(A["jetons"])))
    if A["erreurs"]:
        mauvais.append("erreurs d'analyse")
    if not all(b < 128 for b in T) or T.startswith(b"\xef\xbb\xbf") or b"\r" in T:
        mauvais.append("ASCII, BOM ou CR")
    for rx in (r"SendAsync", r"HttpClient", r"Invoke-WebRequest", r"Invoke-RestMethod", r"Invoke-Expression", r"Start-Process", r"Stop-Process", r"Stop-Computer", r"Restart-Computer", r"\$IsLinux", r"\$IsWindows"):
        if re.search(rx, T.decode("ascii", "replace")):
            mauvais.append(rx)
    ajoute("arret : module a part, 5.1", "sans erreur d'analyse, ASCII sans BOM, rien de propre a PowerShell 7, aucun code reseau a lui", mauvais or "aucun ecart", not mauvais)
    # shutdown.exe : une seule ligne de code de tout le produit, dans une seule fonction
    ou = []
    for d, _, fs in os.walk(RACINE):
        if os.path.relpath(d, RACINE).split(os.sep)[0] in ("banc", ".git", "tools", "outils"):
            continue
        for n in fs:
            if n.lower().endswith((".ps1", ".lua", ".cmd", ".bat")):
                code = re.sub(r"(?s)<#.*?#>", "", lire(os.path.join(d, n)).decode("utf-8", "replace"))
                ou += [(n, l.strip()) for l in code.splitlines() if re.search(r"(?i)shutdown\.exe|Stop-Computer|Restart-Computer|ExitWindowsEx|InitiateSystemShutdown", l.split("#")[0])]
    fonction = re.search(r"(?ms)^function Invoke-ArretExtinction \{.*?^\}", T.decode("ascii"))
    appels = len(re.findall(r"(?m)^[^#\n]*Invoke-ArretExtinction(?! \{)", T.decode("ascii")))
    ajoute("arret : un seul endroit arrete la machine", "shutdown.exe nomme sur une seule ligne de code (dans Invoke-ArretExtinction), appelee une seule fois",
           f"{ou} ; appels {appels}", len(ou) == 1 and ou[0][0] == "readyroom_arret.ps1" and fonction is not None and ou[0][1] in fonction.group(0) and appels == 1)


def porte_arret_entetes():
    mesures = []
    for nom, kw, attendu in (("cochee", {}, "1"), ("cle absente", {"arret": None}, "0"), ("decochee", {"arret": False}, "0"), ("hors forme", {"arret": "oui"}, "0"),
                             ("sans le pilotage", {"case": False}, "0"), ("hors Windows", {}, "0")):
        m = Arret(**kw)
        if nom == "hors Windows":
            m.poser("pas_windows")
        m.faux_dcs()
        m.passer(m.machine("e1"))
        h = m.srv.requetes("GET", "/api/agent/ordres")[0]["entetes"]
        types = h.get("X-RR-Agent-Ordres")
        mesures.append((nom, h.get("X-RR-Agent-Arret-Machine"), types.endswith(",machine-arreter,machine-annuler"), h.get("X-RR-Agent-Arret-Machine") == attendu))
        if nom == "cochee":
            ok_types = types == "rrlog,agent-maj,agent-version,diagnostic," + TYPES_MISSION + ",machine-arreter,machine-annuler"
        else:
            r = m.resultats("e1")
            ajoute("arret : " + nom + ", un ordre recu quand meme", "« refusé sur le serveur », rien ne bouge", f"{r} ; arrets {m.arrets()} ; restes {m.restes()}",
                   r == [("e1", "refuse", REFUS_T)] and intact(m))
        m.arreter()
    ajoute("arret : l'annonce au GET", "X-RR-Agent-Arret-Machine 1 et les deux types seulement case cochee, avec le pilotage, sous Windows ; 0 sinon",
           mesures, ok_types and all(x[3] for x in mesures) and [x[2] for x in mesures] == [True, False, False, False, False, False])


def porte_arret_refus():
    m = Arret()
    m.faux_dcs(joueurs=2)
    cas = (("droit d'éteindre absent", "d1", lambda: m.poser("whoami", "SeChangeNotifyPrivilege  Enabled"), {"preavis": 60}, "droit d'\u00e9teindre absent"),
           ("droit illisible", "d2", lambda: m.poser("whoami", "ILLISIBLE"), {"preavis": 60}, "droit d'\u00e9teindre absent"),
           ("joueurs que l'écran n'avait pas vus", "j1", lambda: m.oter("whoami"), {"preavis": 0, "joueurs_vus": 0}, "des joueurs sont connect\u00e9s"),
           ("ordre inconnu à annuler", "a1", lambda: None, None, RIEN_T))
    for nom, ident, avant, kw, detail in cas:
        avant()
        o = m.annulation(ident, "x") if kw is None else m.machine(ident, **kw)
        m.passer(o)
        ajoute("arret : " + nom + "", "« " + detail + " », rien n'a bouge", f"{m.resultats(ident)} ; arrets {m.arrets()} ; restes {m.restes()} ; vivant {m.vivant()}",
               m.resultats(ident) == [(ident, "refuse", detail)] and intact(m))
    # un hook d'avant la 1.14.0 ne saurait pas prevenir les joueurs : le hook fige, sa vie reecrite
    m.joueurs("DCS.a", 2, "fige")
    time.sleep(1)
    m.vie(version="1.13.0")
    m.passer(m.machine("p1", preavis=60))
    ajoute("arret : pas pret", "« pas prêt : attend la prochaine mission », rien n'a bouge", f"{m.resultats('p1')} ; restes {m.restes()}",
           m.resultats("p1") == [("p1", "refuse", "pas pr\u00eat : attend la prochaine mission")] and intact(m))
    m.arreter()
    m = Arret(regl={"PriseS": -1})
    m.faux_dcs()
    m.passer(m.machine("t1"))
    ajoute("arret : ordre tenu trop longtemps", "« trop tard : redemander », rien n'a bouge", f"{m.resultats('t1')} ; restes {m.restes()}",
           m.resultats("t1") == [("t1", "refuse", TARD_T)] and intact(m))
    m.arreter()


def porte_arret_nominal():
    m = Arret()
    m.faux_dcs()
    a, b = m.rrlog("DCS.a", "20261231_1.rrlog"), m.rrlog("DCS.a", "20261231_2.rrlog", fini=False)
    m.passer(m.machine("m1", texte="TEXTE-DU-PREAVIS"))
    r = m.resultats()
    fait = [i for i, x in enumerate(m.srv.recus) if x["methode"] == "POST" and x["chemin"].endswith("/m1") and x["json"]["statut"] == "fait"]
    apres = [(x["methode"], x["chemin"]) for x in m.srv.recus[fait[0] + 1:]] if fait else None
    ajoute("arret : sans preavis, de bout en bout", "« en-cours » fermeture puis envoi, « fait » « arrêt de Windows demandé » ; un seul arrêt, l'étape « demande » notée avant ; DCS fermé par son hook, aucun processus terminé ; plus aucun appel après « fait »",
           f"{m.en_cours('m1')} ; {r} ; arrets {m.arrets()} ; tues {m.tues()} ; vivant {m.vivant()} ; apres {apres} ; {m.duree:.1f} s",
           m.en_cours("m1") == ["fermeture de DCS", "envoi des .rrlog"] and r == [("m1", "fait", FAIT_T)] and m.arrets() == ["demande"] and not m.tues()
           and not m.vivant() and apres == [] and m.note()[3] == "demande")
    ajoute("arret : les .rrlog partent, meme sans ligne F", "les deux envoyés par la passe de l'arrêt", [os.path.exists(a + ".envoye"), os.path.exists(b + ".envoye")],
           os.path.exists(a + ".envoye") and os.path.exists(b + ".envoye"))
    j = "\n".join(m.journal_machine())
    ajoute("arret : le journal", "identifiant, étape, résultat, nombre de processus terminés ; ni nom, ni chemin, ni texte du préavis", m.journal_machine(),
           "m1 : fermeture de DCS" in j and "processus termines 0" in j and "DCS.a" not in j and m.racine not in j and "TEXTE-DU-PREAVIS" not in m.journal())
    n = len(m.srv.recus)
    m.passer()
    m.passer(mode="extinction")
    reste = len(m.srv.recus) - n
    ajoute("arret : le silence apres la demande", "le passage suivant et le mode extinction n'appellent rien, rien ne s'éteint de plus",
           f"{reste} requête(s) ; arrets {m.arrets()} ; rc {m.rc}", reste == 0 and m.arrets() == ["demande"] and m.note()[3] == "demande" and m.rc == 0)
    m.poser("horloge", "601 601")
    m.passer()
    ajoute("arret : dix minutes apres, la vie normale", "l'ordre noté est effacé, le canal reprend, aucun arrêt de plus",
           f"{len(m.srv.recus) - n} requête(s) ; restes {m.restes()} ; arrets {m.arrets()}",
           len(m.srv.requetes("GET", "/api/agent/ordres")) > 1 and len(m.srv.recus) > n and not [x for x in m.restes() if "envoi.arret" in x] and m.arrets() == ["demande"])
    m.arreter()


def porte_arret_preavis():
    m = Arret(canal={"FinS": 30, "ReseauFinS": 34, "PostFinS": 40, "DelaiGetS": 3, "MajMaxS": 20}, cfg={"maj_mode": "prevenir"})
    m.faux_dcs(joueurs=2)
    m.srv.regler_ordres(statut=204, retard=1)
    ecrire(os.path.join(m.dir_envoi, "readyroom_envoi.ordres"), b"")
    p = m.lancer_async()
    m.srv.poser_ordres({"ordres": [m.machine("pv", preavis=10, texte="Maintenance")]})
    assert attendre(lambda: m.en_cours("pv"), 25), "pas de preavis"
    t0 = time.monotonic()
    mt = m.machine_txt()
    m.srv.poser_ordres({"ordres": [m.machine("pv", preavis=10)]}, {"ordres": [m.machine("pv2", preavis=0), {"id": "rr1", "type": "rrlog", "emis": iso()}, m.ordre("mi1", "mission-pause", depuis="x")]})
    m.finir(p)
    duree = time.monotonic() - t0
    ajoute("arret : le preavis", "« en-cours » « préavis », machine.txt avec le texte ; à son terme : fermeture, envoi, « fait »",
           f"{m.en_cours('pv')} ; machine.txt {mt[:3] if mt else mt} ; {m.resultats('pv')} ; {duree:.1f} s",
           mt is not None and mt[2] == "preavis" and mt[5] == "Maintenance" and m.en_cours("pv") == [PREAVIS_T, "fermeture de DCS", "envoi des .rrlog"]
           and m.resultats("pv") == [("pv", "fait", FAIT_T)] and 8 <= duree <= 25 and m.arrets() == ["demande"] and not m.tues())
    ajoute("arret : d'autres ordres pendant l'arret, le meme deux fois", "« trop tard : redemander » pour les autres ; rien de plus pour le même",
           f"{m.resultats('pv2')} ; {m.resultats('rr1')} ; {m.resultats('mi1')} ; pv {len(m.requete_de('pv'))} résultat", m.resultats("pv2") == [("pv2", "refuse", TARD_T)]
           and m.resultats("rr1") == [("rr1", "refuse", TARD_T)] and m.resultats("mi1") == [("mi1", "refuse", TARD_T)] and len(m.requete_de("pv")) == 1 and m.arrets() == ["demande"])
    j = m.journal()
    ajoute("arret : rien d'autre ne tourne", "après la prise : ni consultation de la version, ni calque ; une seule passe de plus, celle de l'arrêt",
           f"version apres {[x['chemin'] for x in m.srv.recus if x['chemin'] == '/api/agent/version']} ; passes {j.count('passe : debut')}",
           j.count("passe : debut") == 2 and j.index("pv : pris") > j.index("passe : debut"))
    m.arreter()

    m = Arret(canal={"FinS": 40, "ReseauFinS": 45, "PostFinS": 50})
    m.faux_dcs(joueurs=1)
    m.srv.regler_ordres(statut=204, retard=1)
    p = m.lancer_async()
    m.srv.poser_ordres({"ordres": [m.machine("dj", preavis=60)]})
    assert attendre(lambda: m.en_cours("dj"), 25), "pas de preavis"
    time.sleep(2)
    t0 = time.monotonic()
    m.joueurs("DCS.a", 0)
    m.finir(p)
    duree = time.monotonic() - t0
    ajoute("arret : le dernier joueur parti", "le préavis de 60 s finit aussitôt, « fait »", f"{m.resultats('dj')} ; {duree:.1f} s après",
           m.resultats("dj") == [("dj", "fait", FAIT_T)] and duree < 30 and m.arrets() == ["demande"])
    m.arreter()

    # un DCS en marche au compte illisible (aucun etat.txt) n'est jamais compte vide ; aucun DCS : pas de preavis
    m = Arret(canal={"FinS": 25, "ReseauFinS": 28, "PostFinS": 34})
    m.faux_dcs(hook=False)
    m.vie(age=600)
    m.passer(m.machine("il", preavis=6))
    ajoute("arret : compte illisible", "le préavis va à son terme", f"{m.en_cours('il')} ; {m.resultats('il')} ; {m.duree:.1f} s",
           m.en_cours("il")[:1] == [PREAVIS_T] and m.resultats("il") == [("il", "fait", FAIT_T)] and m.duree >= 6)
    m.arreter()
    m = Arret()
    m.passer(m.machine("sd", preavis=300))
    ajoute("arret : aucun DCS en marche", "pas de préavis : fermeture, envoi, « fait » aussitôt", f"{m.en_cours('sd')} ; {m.resultats('sd')} ; {m.duree:.1f} s",
           m.en_cours("sd") == ["fermeture de DCS", "envoi des .rrlog"] and m.resultats("sd") == [("sd", "fait", FAIT_T)] and m.duree < 20 and not m.tues())
    m.arreter()


def porte_arret_annuler():
    for nom, attente in (("au début", 0.0), ("près du terme", 7.0)):
        m = Arret(canal={"FinS": 30, "ReseauFinS": 34, "PostFinS": 40, "MajMaxS": 20})
        m.faux_dcs(joueurs=2)
        m.srv.regler_ordres(statut=204, retard=1)
        p = m.lancer_async()
        m.srv.poser_ordres({"ordres": [m.machine("an", preavis=14)]})
        assert attendre(lambda: m.en_cours("an"), 25), "pas de preavis"
        time.sleep(attente)
        m.srv.poser_ordres({"ordres": [m.annulation("z0", "autre")]}, {"ordres": [m.annulation("z1", "an")]})
        m.finir(p)
        r = {x[0]: x[1:] for x in m.resultats()}
        ajoute("arret : annulation " + nom + "", "un autre id : « rien à annuler » ; le bon : l'ordre « refuse » « annulé », l'annulation « fait » « annulé » ; machine.txt effacé, DCS tourne",
               f"{r} ; restes {m.restes()} ; arrets {m.arrets()}",
               r == {"z0": ("refuse", RIEN_T), "an": ("refuse", ANNULE_T), "z1": ("fait", ANNULE_T)} and intact(m))
        if nom == "près du terme":
            m.passer(m.annulation("z2", "an"))
            ajoute("arret : annuler apres la fin", "« rien à annuler »", m.resultats("z2"), m.resultats("z2") == [("z2", "refuse", RIEN_T)] and intact(m))
        m.arreter()


def porte_arret_decochee():
    for cle in ("arret_machine", "pilotage_serveur"):
        m = Arret(canal={"FinS": 30, "ReseauFinS": 34, "PostFinS": 40, "MajMaxS": 20})
        m.faux_dcs(joueurs=2)
        m.srv.regler_ordres(statut=204, retard=1)
        p = m.lancer_async()
        m.srv.poser_ordres({"ordres": [m.machine("dc", preavis=14)]})
        assert attendre(lambda: m.en_cours("dc"), 25), "pas de preavis"
        time.sleep(1)
        m.cfg[cle] = False
        m.ecrire_cfg()
        m.finir(p)
        ajoute("arret : " + cle + " decochee pendant le preavis", "« refusé sur le serveur », rien ne s'éteint, fichiers effacés",
               f"{m.resultats('dc')} ; restes {m.restes()} ; arrets {m.arrets()}", m.resultats("dc") == [("dc", "refuse", REFUS_T)] and intact(m))
        m.arreter()


def porte_arret_relais():
    # un preavis a cheval sur deux passages
    m = Arret(cfg={"bg_actif": True, "bg_dossier": tempfile.gettempdir() + "/banc_sans_calque"})          # le calque et la mise a jour ont de quoi tourner
    m.faux_dcs(joueurs=2)
    m.srv.regler_ordres(statut=204, retard=1)

    def versions():
        return len([x for x in m.srv.recus if x["chemin"] == "/api/agent/version"])

    def calques():
        return len([l for l in m.journal().splitlines() if "\tcalque\t" in l])

    def consultation_due():
        f = os.path.join(m.paquet, "maj", "etat.json")
        e = json.loads(lire(f, "r").lstrip("\ufeff"))
        e["dernier_appel"] = iso(-7200)
        ecrire(f, json.dumps(e).encode())

    consultation_due()
    m.passer(m.machine("re", preavis=14))
    temoin = (versions(), calques())
    n = m.note()
    mt = m.machine_txt()
    ajoute("arret : le passage qui finit laisse le relais", "note « preavis » avec relais, machine.txt reste, ni fermeture ni arrêt", f"{n and (n[3], n[12])} ; {m.en_cours('re')} ; arrets {m.arrets()}",
           n is not None and n[3] == "preavis" and n[12] == "1" and mt is not None and m.en_cours("re") == [PREAVIS_T] and not m.arrets() and not m.resultats("re") and m.vivant())
    passes = m.journal().count("passe : debut")
    ecrire(os.path.join(m.dir_envoi, "readyroom_envoi.ordres"), ("garde1\trrlog\t%s\n" % iso()).encode())
    consultation_due()
    m.passer()
    ajoute("arret : le suivant reprend et termine", "« fait » ; pendant la reprise : une seule passe (celle de l'arrêt), ni version consultée, ni calque, ni ordre gardé joué (tous faits au passage témoin)",
           f"{m.resultats('re')} ; passes {m.journal().count('passe : debut') - passes} ; témoin version/calque {temoin}, puis {(versions(), calques())} ; gardé {m.resultats('garde1')}",
           m.resultats("re") == [("re", "fait", FAIT_T)] and m.arrets() == ["demande"] and m.journal().count("passe : debut") - passes == 1
           and temoin[0] >= 1 and temoin[1] >= 1 and (versions(), calques()) == temoin and not m.resultats("garde1"))
    m.arreter()
    # l'annulation au passage suivant
    m = Arret()
    m.faux_dcs(joueurs=2)
    m.srv.regler_ordres(statut=204, retard=1)
    m.passer(m.machine("ra", preavis=60))
    m.passer(m.annulation("ra2", "ra"))
    r = {x[0]: x[1:] for x in m.resultats()}
    ajoute("arret : annulation au passage suivant", "les deux ordres rendus, rien ne s'éteint", f"{r} ; restes {m.restes()}",
           r == {"ra": ("refuse", ANNULE_T), "ra2": ("fait", ANNULE_T)} and intact(m))
    m.arreter()
    # le terme passe entre deux passages : l'annulation donnee entre-temps arrive avant toute fermeture
    m = Arret()
    m.faux_dcs(joueurs=2)
    m.poser_note("preavis", relais="1", age=20, fin=-5)
    m.passer(m.annulation("ap", "n1"))
    r = {x[0]: x[1:] for x in m.resultats()}
    ajoute("arret : annulation donnee entre deux passages, terme passe", "le canal se rouvre avant toute fermeture : les deux ordres rendus, rien ne s'éteint", f"{r} ; restes {m.restes()} ; arrets {m.arrets()}",
           r == {"n1": ("refuse", ANNULE_T), "ap": ("fait", ANNULE_T)} and intact(m))
    m.arreter()
    # la case decochee, ou les commandes coupees, entre deux passages
    for cle, resultat in (("arret_machine", [("n1", "refuse", REFUS_T)]), ("pilotage_serveur", [("n1", "refuse", REFUS_T)]), ("ordres", [])):
        m = Arret()
        m.faux_dcs(joueurs=2)
        m.poser_note("preavis", relais="1", age=20, fin=60)
        m.cfg[cle] = False
        m.ecrire_cfg()
        m.passer()
        ajoute("arret : " + cle + " coupe entre deux passages", "l'ordre tombe" + (" : « refusé sur le serveur »" if resultat else " sans résultat (plus de canal)") + ", rien ne s'éteint",
               f"{m.resultats('n1')} ; restes {m.restes()} ; arrets {m.arrets()}", m.resultats("n1") == resultat and intact(m))
        m.arreter()
    # le relais de 170 s est repris ; a 190 s il tombe
    for age, repris in ((170, True), (190, False)):
        m = Arret()
        m.faux_dcs()
        m.joueurs("DCS.a", 2)
        time.sleep(2)
        m.poser_note("preavis", relais="1", age=age, fin=-1)
        m.passer()
        ajoute("arret : relais de %d s" % age, "repris : fermeture et arrêt" if repris else "effacé sans être joué ni rendu",
               f"arrets {m.arrets()} ; {m.resultats('n1')} ; {m.journal_machine()[-3:]}",
               (m.arrets() == ["demande"] and m.resultats("n1") == [("n1", "fait", FAIT_T)]) if repris else (intact(m) and not m.requete_de("n1") and "signe de vie trop vieux" in m.journal()))
        m.arreter()


def porte_arret_redemarrage():
    """A chaque etape, un Windows redemarre (compteur plus petit ; compteur plus grand mais autre demarrage ; signe trop vieux)."""
    m = Arret()
    m.faux_dcs()
    cas = [(e, n, kw) for e in ("preavis", "fermeture", "envoi", "demande") for n, kw in
           (("compteur plus petit", {"compteur": 3600.0}), ("compteur plus grand, autre démarrage", {"boot": -35.0}), ("signe trop vieux", {"age": 700}))]
    # un ordre donne juste apres un demarrage, machine redemarree en 35 s, tache passee a la 50e seconde
    cas.append(("preavis", "redémarrage 80 s après le dernier signe", {"boot": -80.0, "age": 85}))
    for etape, nom, kw in cas:
        ecrire(m.cmd("DCS.a", "machine.txt"), b"RRMACHINE\t1\tpreavis\t2000-01-01T00:00:00Z\t2000-01-01T00:00:00Z\t\tfin\n")
        m.poser_note(etape, relais="1" if etape == "preavis" else "0", **kw)
        n = len(m.srv.recus)
        m.passer(mode="extinction")
        ajoute("arret : %s, %s" % (etape, nom), "effacé sans être joué ni rendu, rien ne s'éteint",
               f"arrets {m.arrets()} ; restes {m.restes()} ; résultats {m.requete_de('n1')}", intact(m) and not m.requete_de("n1") and "efface sans etre joue" in m.journal())
    # les passages periodiques aussi, et les memes notes sans redemarrage mais interrompues
    for etape, kw in (("preavis", {}), ("fermeture", {}), ("envoi", {})):
        m.poser_note(etape, **kw)
        m.passer()
        ajoute("arret : %s interrompue, sans redemarrage" % etape, "un autre passage ne la reprend jamais", f"arrets {m.arrets()} ; restes {m.restes()}",
               intact(m) and not m.requete_de("n1") and "passage interrompu" in m.journal())
    ecrire(m.fichier_note(), b"n'importe quoi\n")
    m.passer()
    ajoute("arret : fichier hors forme", "effacé, rien ne s'éteint", f"restes {m.restes()}", intact(m) and "hors forme" in m.journal())
    m.arreter()


def porte_arret_tue():
    """Un passage coupe a chaque etape, puis le suivant, sans et avec redemarrage : jamais d'arret de plus."""
    def lance(m, preavis):
        m.srv.regler_ordres(statut=204, retard=1)
        m.srv.poser_ordres({"ordres": [m.machine("k1", preavis=preavis)]})
        return m.lancer_async()

    def vise(m, etape):
        return lambda: (m.note() or ["", "", "", ""])[3] == etape

    for etape in ("preavis", "fermeture", "envoi", "demande"):
        for redemarre in (False, True):
            m = Arret(canal={"FinS": 30, "ReseauFinS": 34, "PostFinS": 40, "MajMaxS": 20}, regl={"FermetureS": 30, "EnvoiS": 30})
            if etape == "preavis":
                m.faux_dcs(joueurs=2)
            elif etape == "fermeture":
                m.faux_dcs(mode="sourd")
            else:
                m.faux_dcs()
            if etape == "envoi":
                m.rrlog("DCS.a", "20261231_3.rrlog", fini=False)
                m.srv.regler(retard=25)
            if etape == "demande":
                m.poser("lent")
            p = lance(m, 60 if etape == "preavis" else 0)
            pret = attendre((lambda: m.en_cours("k1")) if etape == "preavis" else (lambda: m.arrets()) if etape == "demande" else vise(m, etape), 30)
            time.sleep(1)
            p.kill()
            p.wait()
            avant = m.arrets()
            n = m.note()
            if redemarre:
                m.poser("horloge", "0 -100000")
            m.srv.regler(retard=0.0)
            m.oter("lent")
            for inst in ("DCS.a",):
                m.joueurs(inst, 2 if etape == "preavis" else 0, "sourd" if etape == "fermeture" else "")
            r0 = len(m.srv.recus)
            m.srv.regler_ordres()
            m.passer()
            silence = len(m.srv.recus) == r0
            attendu_note = etape == "demande" and not redemarre
            ajoute("arret : passage coupe a l'etape %s, %s redemarrage" % (etape, "avec" if redemarre else "sans"),
                   "aucun arrêt de plus ; " + ("silence" if attendu_note else "ordre effacé, le canal reprend"),
                   f"coupé à « {n and n[3]} » ; arrets {avant} puis {m.arrets()} ; silence {silence} ; restes {m.restes()}",
                   pret and n is not None and n[3] == etape and m.arrets() == avant and avant == (["demande"] if etape == "demande" else [])
                   and ((silence and m.note() is not None) if attendu_note else (not silence and m.note() is None and not m.machine_txt())))
            m.arreter()


def porte_arret_sauts():
    # plus de 30 s entre deux tours d'un meme passage (machine suspendue) : l'ordre tombe
    for nom, saut, tombe in (("horloge et compteur +31 s", "31 31", True), ("horloge seule +31 s", "31 0", True), ("compteur seul +31 s", "0 31", True), ("+25 s", "25 25", False)):
        m = Arret(canal={"FinS": 30, "ReseauFinS": 34, "PostFinS": 40, "MajMaxS": 20})
        m.faux_dcs(joueurs=2)
        m.srv.regler_ordres(statut=204, retard=1)
        p = m.lancer_async()
        m.srv.poser_ordres({"ordres": [m.machine("sa", preavis=40)]})
        assert attendre(lambda: m.en_cours("sa"), 25), "pas de preavis"
        time.sleep(2)
        m.poser("horloge", saut)
        time.sleep(4)
        tombe_vu = m.note() is None
        if not tombe:
            m.joueurs("DCS.a", 0)
        m.finir(p)
        ajoute("arret : saut entre deux tours, " + nom, "l'ordre tombe, rien ne s'éteint, rien n'est rendu" if tombe else "l'ordre tient",
               f"tombé {tombe_vu} ; arrets {m.arrets()} ; {m.resultats('sa')} ; restes {m.restes()}",
               (tombe_vu and intact(m) and not m.requete_de("sa") and "passage suspendu" in m.journal()) if tombe else (not tombe_vu and m.resultats("sa") == [("sa", "fait", FAIT_T)]))
        m.arreter()
    # trop vieux juste avant shutdown.exe
    m = Arret(regl={"AgeS": 2})
    m.faux_dcs(mode="sourd")          # la fermeture dure sa borne : l'ordre a alors plus de 2 s
    m.passer(m.machine("vx"))
    ajoute("arret : ordre trop vieux juste avant shutdown.exe", "plus de preavis_s + la borne depuis la réception : il tombe, Windows reste allumé",
           f"arrets {m.arrets()} ; restes {m.restes()} ; {m.resultats('vx')}", not m.arrets() and not m.restes() and not m.resultats("vx") and "trop vieux" in m.journal())
    m.arreter()


def porte_arret_fermeture():
    def jouer(nom, attendu, prepare, tues, instances=("DCS.a",), delai=None):
        m = Arret(instances=instances, canal={"FinS": 20, "ReseauFinS": 24, "PostFinS": 30, "MajMaxS": 12})
        qui = prepare(m)
        m.passer(m.machine("fe"))
        veut = sorted(m.hooks[i].pid for i in tues) if tues else []
        ok = sorted(m.tues()) == veut and m.arrets() == ["demande"] and m.resultats("fe") == [("fe", "fait", FAIT_T)] and (delai is None or delai(m))
        if qui:
            ok = ok and qui(m)
        ajoute("arret : " + nom + "", attendu, f"tués {len(m.tues())} (attendus {len(veut)}) ; {m.resultats('fe')} ; {m.duree:.1f} s", ok)
        m.arreter()

    def gele(m):
        m.faux_dcs(mode="sourd")

    def muet(m):
        m.faux_dcs(hook=False)
        m.vie(age=600)

    jouer("DCS gelé", "pas fermé dans la borne : son processus est terminé, puis envoi et arrêt", gele, ["DCS.a"], delai=lambda m: m.duree >= 8)
    jouer("hook muet", "vie.txt trop vieux : son processus est terminé aussitôt", muet, ["DCS.a"], delai=lambda m: "processus termines 1" in m.journal() and m.duree < 14)

    def une_gelee(m):
        m.faux_dcs("DCS.a")
        m.faux_dcs("DCS.b", mode="sourd")
        return lambda m: not m.vivant("DCS.a") and not m.vivant("DCS.b")

    jouer("deux instances, une gelée", "seul le processus de la gelée est terminé (reconnu par -w)", une_gelee, ["DCS.b"], instances=("DCS.a", "DCS.b"))

    def sans_w(m):
        m.faux_dcs(mode="sourd", ligne='"C:\\DCS World\\bin\\DCS_server.exe" --server')

    jouer("un seul processus sans -w", "c'est le sien : terminé", sans_w, ["DCS.a"])

    def deux_sans_w(m):
        m.faux_dcs("DCS.a", mode="sourd", ligne='"C:\\DCS World\\bin\\DCS.exe"')
        m.faux_dcs("DCS.b", mode="sourd", ligne='"C:\\DCS World\\bin\\DCS.exe"')
        return lambda m: m.vivant("DCS.a") and m.vivant("DCS.b")

    jouer("deux processus sans -w", "dans le doute aucun n'est terminé ; l'arrêt de Windows suit", deux_sans_w, [], instances=("DCS.a", "DCS.b"))

    def illisible(m):
        m.faux_dcs(mode="sourd", ligne=None)
        return lambda m: m.vivant()

    jouer("ligne de commande illisible", "aucun processus n'est terminé", illisible, [])

    def autre_w(m):
        m.faux_dcs(mode="sourd", ligne='DCS_server.exe -w DCS.inconnu')
        return lambda m: m.vivant()

    jouer("un -w qu'on ne reconnaît pas", "aucun processus n'est terminé", autre_w, [])

    # un DCS relance par un autre outil pendant la fermeture d'un second n'est pas referme
    m = Arret(instances=("DCS.a", "DCS.b"), canal={"FinS": 20, "ReseauFinS": 24, "PostFinS": 30, "MajMaxS": 12})
    a = m.faux_dcs("DCS.a")
    m.faux_dcs("DCS.b", mode="sourd")
    m.srv.poser_ordres({"ordres": [m.machine("fr")]})
    p = m.lancer_async()
    assert attendre(lambda: a.poll() is not None, 25), "DCS.a ne se ferme pas"
    time.sleep(2)
    r = m.faux_dcs("DCS.a", hook=False)
    m.finir(p)
    ajoute("arret : DCS relance par un autre outil", "pas refermé ; seul le processus de l'instance gelée est terminé", f"tués {m.tues()} ; relancé vivant {r.poll() is None} ; {m.resultats('fr')}",
           m.tues() == [m.hooks["DCS.b"].pid] and r.poll() is None and m.resultats("fr") == [("fr", "fait", FAIT_T)])
    m.arreter()


def porte_arret_envoi():
    for nom, cfg, regl in (("borne de l'arrêt", {}, {"EnvoiS": 4}), ("borne_extinction_s", {"borne_extinction_s": 4}, {"EnvoiS": 150})):
        m = Arret(cfg=cfg, regl=regl, canal={"FinS": 30, "ReseauFinS": 34, "PostFinS": 40, "MajMaxS": 12})
        m.faux_dcs()
        fs = [m.rrlog("DCS.a", "20261231_%d.rrlog" % i, fini=False) for i in range(5, 8)]          # jeunes et sans ligne F : seule la passe de l'arret les prend
        m.srv.regler(retard=25)
        m.passer(m.machine("en"))
        ajoute("arret : envoi lent coupe a la borne, " + nom + "", "le délai de l'envoi est ramené au temps restant, rien de plus ne commence ; l'arrêt suit",
               f"{m.duree:.1f} s ; envoyés {sum(os.path.exists(f + '.envoye') for f in fs)} ; arrets {m.arrets()} ; {m.resultats('en')}",
               m.duree < 20 and not any(os.path.exists(f + ".envoye") for f in fs) and m.arrets() == ["demande"] and m.resultats("en") == [("en", "fait", FAIT_T)])
        m.arreter()


def porte_arret_windows():
    m = Arret()
    m.faux_dcs()
    m.poser("code", 1190)
    m.passer(m.machine("wr"))
    ajoute("arret : Windows refuse", "« echec » « arrêt refusé par Windows », ordre effacé", f"{m.resultats('wr')} ; arrets {m.arrets()} ; restes {m.restes()}",
           m.resultats("wr") == [("wr", "echec", "arr\u00eat refus\u00e9 par Windows")] and m.arrets() == ["demande"] and not m.restes())
    n = len(m.srv.requetes("GET", "/api/agent/ordres"))
    m.passer(m.annulation("wr2", "wr"))
    ajoute("arret : puis la vie normale", "le canal reprend ; « rien à annuler »", m.resultats("wr2"),
           len(m.srv.requetes("GET", "/api/agent/ordres")) > n and m.resultats("wr2") == [("wr2", "refuse", RIEN_T)] and m.arrets() == ["demande"])
    m.arreter()
    m = Arret()
    m.faux_dcs()
    m.srv.regler_ordres_post(coupe=True)
    m.passer(m.machine("sr"))
    faits = [x for x in m.srv.recus if x["methode"] == "POST" and x["chemin"].endswith("/sr") and b'"fait"' in x["brut"]]
    ajoute("arret : « fait » sans reponse", "nouveaux essais dans la borne, puis le silence ; un seul arrêt",
           f"{len(faits)} essai(s) ; {m.duree:.1f} s ; arrets {m.arrets()}", len(faits) >= 2 and m.arrets() == ["demande"] and m.note()[3] == "demande" and m.duree < 30)
    n = len(m.srv.recus)
    m.passer()
    ajoute("arret : puis rien", "aucun appel au passage suivant", len(m.srv.recus) - n, len(m.srv.recus) == n and m.arrets() == ["demande"])
    m.arreter()


# ---- apres la relecture 1 : pas d'arret sans avoir entendu la Ready Room, et les mineurs
LONG = {"FinS": 30, "ReseauFinS": 34, "PostFinS": 40, "MajMaxS": 20}
MUETTE = "non entendue"


def suivre(m, *ordres):
    """Un passage en route : les ordres au premier GET, la reponse par defaut ensuite ; rend le processus."""
    p = m.lancer_async()
    m.srv.poser_ordres({"ordres": list(ordres)})
    return p


def abandons(m):
    return [l for l in m.journal_machine() if "abandonne" in l]


def entre(m, debut, fin):
    """Les secondes, au journal (a la seconde pres), de la derniere ligne qui porte « debut » a la derniere qui porte « fin » ; -1 s'il en manque une."""
    t = {}
    for l in m.journal().splitlines():
        for cle in (debut, fin):
            if cle in l:
                t[cle] = datetime.datetime.strptime(l.split("\t")[0][:19], "%Y-%m-%dT%H:%M:%S")
    return int((t[fin] - t[debut]).total_seconds()) if len(t) == 2 else -1


ESSAI_ENTENDU = r"""
param([string]$Envoi)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0
function Write-Journal { param($Nom, $Texte) }
function Get-ErreurInterne { param($Ex) return $Ex }
. (Join-Path $Envoi 'readyroom_arret.ps1')
function Test-ArretCases { return $true }
function Get-ArretToutes { return $null }
function Get-ArretComptes { param($Toutes) [pscustomobject]@{ Tourne = $true; Joueurs = 2 } }
function Write-ArretFichier { }
function Set-ArretCrochets { }
function Stop-Arret { param($Raison) $script:tombe = $true; $script:Arret = $null }
function Jouer {
    param($Entendu, $Attente = $null, [switch]$Garde, [double]$Fin = -10)
    $c = (Get-ArretHorloge).Compteur
    $script:Arret = [pscustomobject]@{ Id = 'u'; Etape = 'preavis'; Fin = [DateTime]::UtcNow.AddSeconds($Fin); Signe = [DateTime]::UtcNow; Instances = @() }
    $script:ArretPret = $false; $script:tombe = $false; $script:ArretSuivi = $null
    $script:ArretCanalC = $c - 200
    $script:ArretEntenduC = $null
    if ($null -ne $Entendu) { $script:ArretEntenduC = $c - $Entendu }
    $script:ArretAttenteC = $null
    if ($null -ne $Attente) { $script:ArretAttenteC = $c - $Attente }
    if ($Garde) { Invoke-ArretTour -Garde } else { Invoke-ArretTour }
    if ($script:tombe) { return 'tombe' }
    if ($script:ArretPret) { return 'ferme' }
    return 'attend'
}
[ordered]@{
    e39 = (Jouer -Entendu 39); e41 = (Jouer -Entendu 41); jamais = (Jouer -Entendu $null); a59 = (Jouer -Entendu $null -Attente 59); a61 = (Jouer -Entendu 100 -Attente 61)
    garde = (Jouer -Entendu 1 -Garde); gardea = (Jouer -Entendu $null -Attente 61 -Garde); avant = (Jouer -Entendu 1 -Fin 30)
} | ConvertTo-Json -Compress
"""


def porte_arret_entendu_regle():
    d = tempfile.mkdtemp(prefix="rrarrent_")
    TMPS.append(d)
    script = os.path.join(d, "essai.ps1")
    ecrire(script, ESSAI_ENTENDU.encode("ascii"))
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", script, ENVOI], capture_output=True, timeout=120)
    try:
        v = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        v = {"erreur": (r.stdout + r.stderr).decode("utf-8", "replace")[-600:]}
    ajoute("arret : la regle du dernier GET repondu, constantes reelles (40 s, 60 s)",
           "préavis fini : répondu depuis 39 s, la fermeture ; 41 s ou jamais, on attend ; 59 s d'attente, encore ; 61 s, l'ordre tombe ; après une requête (-Garde) ni l'un ni l'autre ; préavis en cours : rien",
           v, v == {"e39": "ferme", "e41": "attend", "jamais": "attend", "a59": "attend", "a61": "tombe", "garde": "attend", "gardea": "attend", "avant": "attend"})


def porte_arret_entendu():
    """Un preavis de ce passage : la Ready Room ne repond plus apres l'ordre."""
    regl = {"EntenduS": 3, "AttenteS": 12}
    for nom, ensuite in (("annulation", "an"), ("204", None)):
        m = Arret(canal=LONG, regl=regl)
        m.faux_dcs(joueurs=2)
        m.srv.regler_ordres(statut=502)
        p = suivre(m, m.machine("se", preavis=5))
        assert attendre(lambda: m.en_cours("se"), 25), "pas de preavis"
        time.sleep(8)
        avant = (m.note() or ["", "", "", ""])[3], list(m.arrets()), m.vivant()
        if ensuite:
            m.srv.poser_ordres({"ordres": [m.annulation("se2", "se")]})
        else:
            m.srv.regler_ordres(statut=204, retard=1)
        m.finir(p)
        r = {x[0]: x[1:] for x in m.resultats()}
        ajoute("arret : 502 apres l'ordre, preavis fini, puis " + nom,
               "rien ne se ferme tant que rien ne répond ; " + ("l'annulation passe : les deux ordres rendus, rien ne s'éteint" if ensuite else "un 204 : la fermeture, « fait »"),
               f"à 8 s {avant} ; {r} ; arrets {m.arrets()}",
               avant == ("preavis", [], True) and ((r == {"se": ("refuse", ANNULE_T), "se2": ("fait", ANNULE_T)} and intact(m)) if ensuite
                                                   else (r == {"se": ("fait", FAIT_T)} and m.arrets() == ["demande"])))
        m.arreter()
    m = Arret(canal=LONG, regl={"EntenduS": 3, "AttenteS": 6})
    m.faux_dcs(joueurs=2)
    m.srv.regler_ordres(statut=502)
    m.passer(m.machine("mu", preavis=5))
    ajoute("arret : muette jusqu'au bout de l'attente", "l'ordre tombe : machine allumée, DCS en marche, aucun résultat, une ligne au journal",
           f"abandon {entre(m, 'mu : pris', 'abandonne')} s après la prise (préavis 5 + attente 6) ; {abandons(m)} ; restes {m.restes()} ; {m.resultats('mu')}",
           intact(m) and not m.requete_de("mu") and len(abandons(m)) == 1 and MUETTE in abandons(m)[0] and 10 <= entre(m, "mu : pris", "abandonne") <= 15)
    m.arreter()
    for code in (401, 403, 404):
        m = Arret(canal=LONG)
        m.faux_dcs(joueurs=2)
        m.srv.regler_ordres(statut=code)
        m.passer(m.machine("rf", preavis=60))
        ajoute("arret : %d pendant le preavis" % code, "l'ordre tombe aussitôt, rien ne s'éteint", f"{m.duree:.1f} s ; {abandons(m)} ; restes {m.restes()}",
               intact(m) and not m.requete_de("rf") and len(abandons(m)) == 1 and "refuse par la Ready Room" in abandons(m)[0] and m.duree < 20)
        m.arreter()


def porte_arret_entendu_repris():
    """Un preavis repris, le terme passe : ce passage n'a rien entendu."""
    m = Arret(canal=LONG)
    m.faux_dcs(joueurs=2)
    m.poser_note("preavis", relais="1", age=20, fin=-5)
    m.srv.poser_ordres({"statut": 502}, {"statut": 502}, {"statut": 502}, {"ordres": [m.annulation("rp2", "n1")]})
    m.passer()
    r = {x[0]: x[1:] for x in m.resultats()}
    ajoute("arret : repris, 502 puis annulation", "plusieurs 502 après le terme : la fermeture attend, l'annulation passe", f"{m.duree:.1f} s ; {r} ; arrets {m.arrets()}",
           r == {"n1": ("refuse", ANNULE_T), "rp2": ("fait", ANNULE_T)} and intact(m) and m.duree >= 5)
    m.arreter()
    m = Arret(canal=LONG)
    m.faux_dcs(joueurs=2)
    m.poser_note("preavis", relais="1", age=20, fin=-5)
    m.srv.regler_ordres(statut=401)
    m.passer()
    ajoute("arret : repris, 401", "l'ordre tombe au premier GET, rien ne s'éteint", f"{m.duree:.1f} s ; {abandons(m)}",
           intact(m) and not m.requete_de("n1") and len(abandons(m)) == 1 and "refuse par la Ready Room" in abandons(m)[0])
    m.arreter()


def porte_arret_attente():
    """Addendum 3 : l'attente tient dans le canal ; le passage qui finit en attendant laisse le relais, une fois."""
    def premier(m):
        m.faux_dcs(joueurs=2)
        m.srv.regler_ordres(statut=502)
        m.passer(m.machine("at", preavis=7))
        n = m.note()
        return n is not None and n[3] == "preavis" and n[12] == "2" and not m.arrets() and not m.tues() and not m.resultats("at") and m.vivant()

    canal = {"FinS": 14, "ReseauFinS": 16, "PostFinS": 22, "MajMaxS": 12}
    for nom, reponse in (("(a) une annulation", "an"), ("(b) un 204", "204")):
        m = Arret(canal=canal, regl={"EntenduS": 3})
        ok = premier(m)
        ajoute("arret : preavis fini, muette jusqu'a la fin du canal " + nom[:3], "étape « préavis », relais d'attente (2), rien de fermé", f"{m.note() and (m.note()[3], m.note()[12])} ; arrets {m.arrets()}", ok)
        m.srv.regler_ordres(statut=204, retard=1)
        m.passer(*([m.annulation("at2", "at")] if reponse == "an" else []))
        r = {x[0]: x[1:] for x in m.resultats()}
        ajoute("arret : au passage suivant, " + nom, "annulé, rien ne s'éteint" if reponse == "an" else "la fermeture commence : « fait »", f"{r} ; arrets {m.arrets()} ; restes {m.restes()}",
               (r == {"at": ("refuse", ANNULE_T), "at2": ("fait", ANNULE_T)} and intact(m)) if reponse == "an" else (r == {"at": ("fait", FAIT_T)} and m.arrets() == ["demande"]))
        m.arreter()
    # (c) les vraies 60 s, dans un canal assez long
    m = Arret(canal=canal, regl={"EntenduS": 3})
    ok = premier(m)
    ecrire(os.path.join(m.dir_envoi, "readyroom_ordres.ps1"), reduit("readyroom_ordres.ps1", "Ordres", dict(CANAL, FinS=85, ReseauFinS=90, PostFinS=96, DelaiGetS=3, MajMaxS=12)))
    lignes_avant = len(abandons(m))
    m.passer()
    ajoute("arret : au passage suivant, (c) muette 60 s", "l'ordre tombe 60 s après l'ouverture du canal : machine allumée, aucun résultat, une ligne au journal",
           f"abandon {entre(m, 'canal ouvert', 'abandonne')} s après l'ouverture du canal ; {abandons(m)} ; restes {m.restes()} ; arrets {m.arrets()}",
           ok and lignes_avant == 0 and len(abandons(m)) == 1 and MUETTE in abandons(m)[0] and intact(m) and not m.requete_de("at") and 59 <= entre(m, "canal ouvert", "abandonne") <= 65)
    m.arreter()
    m = Arret()
    m.faux_dcs(joueurs=2)
    m.poser_note("preavis", relais="2", age=20, fin=-5)
    m.srv.regler_ordres(statut=502)
    m.passer()
    ajoute("arret : le canal finit pendant la seconde attente", "pas de second relais : l'ordre tombe", f"{m.duree:.1f} s ; {abandons(m)} ; restes {m.restes()}",
           intact(m) and len(abandons(m)) == 1 and MUETTE in abandons(m)[0] and m.duree < 30)
    m.arreter()


def porte_arret_extinction():
    """Un passage extinction pendant le preavis : l'ordre tombe, les .rrlog partent."""
    m = Arret()
    m.faux_dcs(joueurs=2)
    a, b = m.rrlog("DCS.a", "20261231_8.rrlog"), m.rrlog("DCS.a", "20261231_9.rrlog", fini=False)
    ecrire(m.cmd("DCS.a", "machine.txt"), b"RRMACHINE\t1\tpreavis\t2000-01-01T00:00:00Z\t2000-01-01T00:00:00Z\t\tfin\n")
    m.poser_note("preavis", relais="1", age=5, fin=60)
    m.passer(mode="extinction")
    ajoute("arret : extinction pendant le preavis", "ordre et machine.txt effacés, les .rrlog envoyés (même sans ligne F), aucun arrêt, aucun résultat",
           f"envoyés {[os.path.exists(f + '.envoye') for f in (a, b)]} ; restes {m.restes()} ; {abandons(m)}",
           os.path.exists(a + ".envoye") and os.path.exists(b + ".envoye") and intact(m) and not m.requete_de("n1") and len(abandons(m)) == 1)
    m.arreter()
    m = Arret(canal=LONG)
    m.faux_dcs(joueurs=2)
    m.srv.regler_ordres(statut=204, retard=1)
    p = suivre(m, m.machine("ex", preavis=60))
    assert attendre(lambda: m.en_cours("ex"), 25), "pas de preavis"
    a = m.rrlog("DCS.a", "20261231_10.rrlog", fini=False)
    m.passer(mode="extinction")
    m.finir(p)
    ajoute("arret : extinction qui fait ceder le passage en preavis", "le passage cède avec le relais, l'extinction fait tomber l'ordre et envoie",
           f"envoyé {os.path.exists(a + '.envoye')} ; restes {m.restes()} ; arrets {m.arrets()} ; {m.resultats('ex')} ; {m.journal_machine()[-3:]}",
           os.path.exists(a + ".envoye") and intact(m) and not m.resultats("ex") and "extinction pendant le preavis" in m.journal())
    m.arreter()


def porte_arret_relance():
    """Un DCS dont le processus est termine, relance avec son hook pendant la fermeture d'un autre."""
    m = Arret(instances=("DCS.a", "DCS.b"), canal={"FinS": 20, "ReseauFinS": 24, "PostFinS": 30, "MajMaxS": 12})
    a = m.faux_dcs("DCS.a", hook=False)
    m.vie("DCS.a", age=600)
    b = m.faux_dcs("DCS.b", mode="sourd")
    p = suivre(m, m.machine("rl"))
    assert attendre(lambda: a.poll() is not None and not tenu(m.chemin("DCS.a", "Logs", "dcs.log")), 25), "DCS.a ne se termine pas"
    time.sleep(1)
    reste = m.machine_txt("DCS.a")
    r = m.faux_dcs("DCS.a")
    m.finir(p)
    time.sleep(2)
    ajoute("arret : DCS termine puis relance, avec son hook", "son machine.txt effacé aussitôt : le relancé vit et n'est pas terminé à nouveau ; seule la gelée l'est ensuite",
           f"machine.txt {reste} ; tués {m.tues()} (anciens {a.pid}, {b.pid}) ; relancé vivant {r.poll() is None} ; {m.resultats('rl')}",
           reste is None and r.poll() is None and m.tues() == [a.pid, b.pid] and m.resultats("rl") == [("rl", "fait", FAIT_T)] and "processus termines 2" in m.journal())
    m.arreter()


ESSAI_STRICT = r"""
param([string]$Envoi, [string]$Racine)
$ErrorActionPreference = 'Stop'
. (Join-Path $Envoi 'readyroom_maj.ps1')
$r = [ordered]@{ sans = @(Get-InstancesAvecAgent -Racine $Racine -DossierEnregistrements '').Count; avec = 'liste' }
try { $null = @(Get-InstancesAvecAgent -Racine $Racine -DossierEnregistrements '' -Strict) } catch { $r.avec = 'leve' }
$r | ConvertTo-Json -Compress
"""

# la lecture de la liste echoue pour l'arret (-Strict) tant que le fichier <banc>/illisible est la : acces refuse, que root ne sait pas provoquer
LISTE_ILLISIBLE = r"""
$script:ListeVraie = ${function:Get-InstancesAvecAgent}
function Get-InstancesAvecAgent { param([string]$Racine, [string]$DossierEnregistrements, [switch]$Strict)
    if ($Strict -and [System.IO.File]::Exists($script:BancDir + '/illisible')) { throw (New-Object System.UnauthorizedAccessException) }
    & $script:ListeVraie -Racine $Racine -DossierEnregistrements $DossierEnregistrements -Strict:$Strict }
"""


def porte_arret_lecture():
    """La liste des instances illisible ou retrecie n'est jamais « aucun joueur »."""
    d = tempfile.mkdtemp(prefix="rrarrlec_")
    TMPS.append(d)
    script, pas_un_dossier = os.path.join(d, "essai.ps1"), os.path.join(d, "fichier")
    ecrire(script, ESSAI_STRICT.encode("ascii"))
    ecrire(pas_un_dossier, b"x")
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", script, ENVOI, pas_un_dossier], capture_output=True, timeout=120)
    try:
        v = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        v = {"erreur": (r.stdout + r.stderr).decode("utf-8", "replace")[-600:]}
    ajoute("arret : une racine illisible leve pour l'arret", "Get-InstancesAvecAgent : liste vide comme avant ; avec -Strict, elle lève", v, v == {"sans": 0, "avec": "leve"})

    def monde_illisible():
        m = Arret(canal=LONG)
        f = os.path.join(m.dir_envoi, "readyroom_arret.ps1")
        ecrire(f, lire(f) + LISTE_ILLISIBLE.encode("ascii"))
        return m

    for preavis in (0, 60):
        m = monde_illisible()
        m.faux_dcs(joueurs=2)
        m.poser("illisible")
        m.passer(m.machine("le", preavis=preavis))
        r = m.resultats("le")
        ajoute("arret : liste illisible a la prise, preavis %d" % preavis, "« echec », rien n'est touché", f"{r} ; arrets {m.arrets()} ; restes {m.restes()}",
               r == [("le", "echec", "UnauthorizedAccessException")] and intact(m))
        m.arreter()
    m = monde_illisible()
    m.faux_dcs(joueurs=2)
    m.srv.regler_ordres(statut=204, retard=1)
    p = suivre(m, m.machine("lp", preavis=12))
    assert attendre(lambda: m.en_cours("lp"), 25), "pas de preavis"
    t0 = time.monotonic()
    time.sleep(1)
    m.poser("illisible")
    m.joueurs("DCS.a", 0)
    time.sleep(5)
    pendant = (m.note() or ["", "", "", ""])[3], list(m.arrets())
    m.finir(p)
    duree = time.monotonic() - t0
    ajoute("arret : liste illisible pendant le preavis", "le préavis va à son terme, puis les instances connues sont fermées",
           f"à 6 s {pendant} ; {duree:.1f} s ; {m.resultats('lp')} ; vivant {m.vivant()}",
           pendant == ("preavis", []) and duree >= 10 and m.resultats("lp") == [("lp", "fait", FAIT_T)] and not m.vivant())
    m.arreter()
    m = Arret(instances=("DCS.a", "DCS.b"), canal=LONG)
    m.faux_dcs("DCS.a", joueurs=1)
    m.faux_dcs("DCS.b", joueurs=2)
    m.srv.regler_ordres(statut=204, retard=1)
    p = suivre(m, m.machine("lr", preavis=12))
    assert attendre(lambda: m.en_cours("lr"), 25), "pas de preavis"
    t0 = time.monotonic()
    time.sleep(1)
    os.remove(m.chemin("DCS.b", "Scripts", "Hooks", "readyroom_agent.lua"))
    m.joueurs("DCS.a", 0)
    time.sleep(5)
    pendant = (m.note() or ["", "", "", ""])[3], list(m.arrets())
    m.finir(p)
    duree = time.monotonic() - t0
    ajoute("arret : liste retrecie pendant le preavis", "l'instance vue à la prise et absente compte comme illisible : terme attendu, puis son DCS est fermé aussi",
           f"à 6 s {pendant} ; {duree:.1f} s ; {m.resultats('lr')} ; vivants {m.vivant('DCS.a')} {m.vivant('DCS.b')}",
           pendant == ("preavis", []) and duree >= 10 and m.resultats("lr") == [("lr", "fait", FAIT_T)] and not m.vivant("DCS.a") and not m.vivant("DCS.b"))
    m.arreter()
    m = Arret(canal=LONG)
    m.faux_dcs()
    m.poser_note("preavis", relais="1", age=5, fin=8, instances=[m.chemin("DCS.a"), m.chemin("DCS.parti")])
    m.srv.regler_ordres(statut=204, retard=1)
    m.passer()
    ajoute("arret : liste retrecie entre deux passages", "la note porte les instances : l'absente compte comme illisible, terme attendu", f"{m.duree:.1f} s ; {m.resultats('n1')}",
           m.duree >= 7 and m.resultats("n1") == [("n1", "fait", FAIT_T)] and m.arrets() == ["demande"])
    m.arreter()


def porte_arret_mission_arretee():
    for age, vide in ((60, False), (360, True)):
        m = Arret(canal=LONG)
        m.faux_dcs(hook=False)
        m.vie(age=600)
        ecrire(m.chemin("DCS.a", "Logs", "ReadyRoom", "etat", "etat.txt"), ("RRETAT\t1\t%s\tmission-arretee\t%s\t\t\tfin\n" % (iso(-age), iso(-age))).encode())
        m.srv.regler_ordres(statut=204, retard=1)
        m.passer(m.machine("ms", preavis=8))
        ajoute("arret : mission arretee depuis %d min" % (age // 60), "0 joueur : pas de préavis" if vide else "illisible : le préavis va à son terme",
               f"{m.en_cours('ms')} ; {m.duree:.1f} s ; {m.resultats('ms')}",
               m.resultats("ms") == [("ms", "fait", FAIT_T)] and ((PREAVIS_T not in m.en_cours("ms")) if vide else (m.en_cours("ms")[:1] == [PREAVIS_T] and m.duree >= 8)))
        m.arreter()


def porte_arret_relais_garde():
    """Un passage coupe entre la garde de l'ordre et sa reprise ne laisse pas de relais."""
    m = Arret()
    m.faux_dcs(joueurs=2)
    f = os.path.join(m.dir_envoi, "readyroom_arret.ps1")
    ecrire(f, lire(f) + ("\n$script:ContexteVrai = ${function:Set-ArretContexte}\n"
                          "function Set-ArretContexte { param($Cfg, [string]$Paquet, [string]$Config)\n"
                          "    if ([System.IO.File]::Exists($script:BancDir + '/coupe')) { [System.Environment]::Exit(7) }\n"
                          "    & $script:ContexteVrai -Cfg $Cfg -Paquet $Paquet -Config $Config }\n").encode("ascii"))
    m.poser("coupe")
    m.poser_note("preavis", relais="1", age=5, fin=60)
    rc = m.passer()
    n = m.note()
    ajoute("arret : coupe entre la garde et la reprise", "la note porte déjà relais 0", f"rc {rc} ; {n and (n[3], n[12])}", rc == 7 and n is not None and n[3] == "preavis" and n[12] == "0")
    m.oter("coupe")
    m.passer()
    ajoute("arret : puis le passage suivant", "ordre effacé sans être joué ni rendu", f"restes {m.restes()} ; {m.requete_de('n1')}",
           intact(m) and not m.requete_de("n1") and "passage interrompu" in m.journal())
    m.arreter()


def porte_arret_duree():
    """Le pire moment, avec les vraies constantes : preavis fini a la fin du canal, tout le reste a sa borne."""
    def cste(f, nom):
        return int(re.search(r"(?m)^\$script:%s = (\d+)" % nom, lire(os.path.join(ENVOI, f), "r")).group(1))
    c = {n: cste("readyroom_arret.ps1", "Arret" + n) for n in ("DelaiS", "FermetureS", "LibereS", "EnvoiS", "FaitS")}
    fin = cste("readyroom_ordres.ps1", "OrdresReseauFinS")
    pire = fin + c["DelaiS"] + c["FermetureS"] + c["LibereS"] + c["DelaiS"] + c["EnvoiS"] + c["FaitS"]
    ajoute("arret : le pire moment dans les 10 min de la tache (calculé)", "calculé sur les constantes du code, rien n'est joué : fin du canal (l'attente d'un GET répondu y tient) + « en-cours » + fermeture + libération + « en-cours » + envoi + « fait » : 570 s au plus",
           f"{fin}+{c['DelaiS']}+{c['FermetureS']}+{c['LibereS']}+{c['DelaiS']}+{c['EnvoiS']}+{c['FaitS']} = {pire} s", pire <= 570)


PORTES = (porte_module, porte_nominale, porte_get_long, porte_deux_passages, porte_cession, porte_deux_instances_et_annulation, porte_refus_sans_hook,
          porte_prise_et_retrait, porte_sans_reponse, porte_liste, porte_case_decochee, porte_course_prise_retrait, porte_decochee_en_plein_passage,
          porte_dossier_garde, porte_cession_suivi, porte_dossier_et_maj, porte_pause_auto_regles, porte_pause_auto_etat, porte_pause_auto_case,
          porte_pause_auto_illisible, porte_pause_auto_ecriture, porte_pause_auto_hook, porte_fin_de_passage,
          porte_depot_module, porte_depot_nominal, porte_depot_taille, porte_depot_refus, porte_depot_echecs, porte_depot_coupure, porte_depot_tue, porte_depot_annuler,
          porte_depot_un_a_la_fois, porte_depot_decochee, porte_suppression, porte_relance, porte_remplacer, porte_corbeille, porte_bot, porte_bot_originaux, porte_hors_mission, porte_ecritures_sans_trou, porte_liste_relue,
          porte_arret_module, porte_arret_entetes, porte_arret_refus, porte_arret_nominal, porte_arret_preavis, porte_arret_annuler, porte_arret_decochee, porte_arret_relais,
          porte_arret_redemarrage, porte_arret_tue, porte_arret_sauts, porte_arret_fermeture, porte_arret_envoi, porte_arret_windows, porte_arret_duree,
          porte_arret_entendu_regle, porte_arret_entendu, porte_arret_entendu_repris, porte_arret_attente, porte_arret_extinction, porte_arret_relance, porte_arret_lecture,
          porte_arret_mission_arretee, porte_arret_relais_garde)


def du_groupe(portes, groupe):
    if groupe is None:
        return list(portes)
    arret = [f for f in portes if f.__name__.startswith("porte_arret_")]
    if groupe.startswith("arret-"):
        return arret[{"arret-1": 0, "arret-2": 1}[groupe]::2]
    hors = [f for f in portes if f not in arret]
    coupe = [f.__name__ for f in hors].index("porte_depot_module")
    return hors[:coupe] if groupe == "pilotage" else hors[coupe:]


GROUPE = os.environ.get("RR_GROUPE")
if GROUPE not in (None, "pilotage", "depot", "arret-1", "arret-2"):
    sys.exit("RR_GROUPE inconnu : %r (pilotage, depot, arret-1 ou arret-2)" % GROUPE)
choix = os.environ.get("RR_PORTES")                                          # la mise au point : seulement ces portes
jouees = [f for f in du_groupe(PORTES, GROUPE) if not choix or f.__name__ in choix.split(",")]
if GROUPE is not None and not jouees:
    sys.exit("RR_GROUPE=%s : aucune porte jouee (RR_PORTES=%s)" % (GROUPE, choix))

try:
    Monde.requete_de_tout = lambda self, ident: [r for r in self.srv.recus if r["methode"] == "POST" and r["chemin"] == "/api/agent/ordres/" + ident]
    for f in jouees:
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
