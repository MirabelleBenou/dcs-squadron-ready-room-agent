#!/usr/bin/env python3
"""Banc du pilotage des missions cote agent (1.11.0) : le vrai script d'envoi contre le faux serveur, et le vrai hook (lua5.1, DCS de doublures,
temps reel : banc/pilotage_reel.lua) de l'autre cote du dossier commande. Les durees sont ramenees a quelques secondes dans les copies des modules.

Usage : python3 -B portes_pilotage.py          (PWSH = chemin de pwsh, par defaut `pwsh` ; lua5.1 dans le PATH)
Code de sortie : 1 s'il reste au moins un ecart.
"""
import datetime
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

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
TYPES_MISSION = "mission-charger,mission-relancer,mission-pause,mission-reprendre,mission-arreter,mission-annuler"
CANAL = {"FinS": 12, "ReseauFinS": 14, "GetMinS": 2, "PostFinS": 16, "PostMinS": 1, "RrlogMaxS": 6, "RrlogEnvoiS": 7, "MajMaxS": 5, "DelaiGetS": 8, "DelaiPostS": 2,
         "RepliS": 2, "RapideS": 1}
PILOTE = {"PriseS": 6, "ChargementS": 8, "DelaiPostS": 2, "DelaiCedeS": 1, "ListeRepriseS": 2}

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
    def __init__(self, instances=("DCS.a",), case=True, canal=None, pilote=None, cfg=None):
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
    ajoute("pilotage : case cochee, les types annonces", "les six types de mission a la suite des quatre, X-RR-Agent-Pilotage-Serveur 1",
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


try:
    Monde.requete_de_tout = lambda self, ident: [r for r in self.srv.recus if r["methode"] == "POST" and r["chemin"] == "/api/agent/ordres/" + ident]
    for f in (porte_module, porte_nominale, porte_get_long, porte_deux_passages, porte_cession, porte_deux_instances_et_annulation, porte_refus_sans_hook,
              porte_prise_et_retrait, porte_sans_reponse, porte_liste, porte_case_decochee, porte_course_prise_retrait, porte_decochee_en_plein_passage,
              porte_dossier_garde, porte_cession_suivi, porte_dossier_et_maj):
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
