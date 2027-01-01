"""Fabrication des releases du banc de la mise a jour (partagee par portes_maj.py et par le banc de l'assistant) : la copie du banc de
readyroom_maj.ps1 (trois constantes remplacees), le maj.json, les fichiers d'une release et son archive."""
import hashlib
import io
import json
import os
import re
import zipfile

ici = os.path.dirname(os.path.abspath(__file__))
RACINE = os.environ.get("AGENT_RACINE") or os.path.dirname(os.path.dirname(ici))


def lire(chemin, mode="rb"):
    with open(chemin, mode) as f:
        return f.read()


def ecrire(chemin, octets):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "wb") as f:
        f.write(octets)


def sha(b):
    return hashlib.sha256(b).hexdigest()


# ------------------------------------------------------------------ le module du banc et les releases
SRC_MODULE = lire(os.path.join(RACINE, "envoi", "readyroom_maj.ps1"), "r")


def module_banc(port, schema="https", hotes=("127.0.0.1",), delai_appel=None, delai_tel=None, extra=""):
    """La copie du banc de readyroom_maj.ps1 : trois constantes remplacees (et, au besoin, un delai) ; `extra` : du texte ajoute a la fin
    (une doublure qui redefinit une fonction)."""
    t = SRC_MODULE
    subs = [(r"(?m)^\$script:MajOrigine = '.*'$", "$script:MajOrigine = 'http://127.0.0.1:%d/depot/'" % port),
            (r"(?m)^\$script:MajRedirectionSchema = '.*'$", "$script:MajRedirectionSchema = '%s'" % schema),
            (r"(?m)^\$script:MajRedirectionPort = \d+", "$script:MajRedirectionPort = %d" % port),
            (r"(?m)^\$script:MajRedirectionHotes = .*$", "$script:MajRedirectionHotes = @(" + ", ".join("'%s'" % h for h in hotes) + ")")]
    if delai_appel is not None:
        subs.append((r"(?m)^\$script:MajDelaiAppelS = \d+", "$script:MajDelaiAppelS = %d" % delai_appel))
    if delai_tel is not None:
        subs.append((r"(?m)^\$script:MajDelaiTelechargementS = \d+", "$script:MajDelaiTelechargementS = %d" % delai_tel))
    for rx, rep in subs:
        t, n = re.subn(rx, lambda m, rep=rep: rep, t)
        assert n == 1, rx
    return (t + extra).encode("ascii")


def maj_json(version, tache=1, chargeur="1", noyau="1.3.0"):
    return (json.dumps({"version": version, "tache": tache, "chargeur": chargeur, "noyau": noyau}, indent=2) + "\n").encode("utf-8")


def fichiers_release(version, port, tache=1, chargeur="1", marque="release", schema="https", hotes=("127.0.0.1",), noyau_v=None):
    """Les fichiers d'une release (chemin relatif -> octets), faits des vrais fichiers du depot, le noyau et le manifeste a la version voulue."""
    nv = noyau_v or version.replace("RRA-V", "")
    f = {}
    ldr = lire(os.path.join(RACINE, "readyroom_agent.lua"))
    if chargeur != "1":
        ldr = ldr.replace(b'RR_CHARGEUR = "1"', b'RR_CHARGEUR = "%s"' % chargeur.encode())
    f["readyroom_agent.lua"] = ldr
    f["readyroom_agent_noyau.lua"] = re.sub(rb'RR_VERSION = "[^"]*"', lambda _m: b'RR_VERSION = "%s"' % nv.encode(), lire(os.path.join(RACINE, "readyroom_agent_noyau.lua")), count=1)    # addendum 1 (A5) : la version du depot n'est pas ecrite ici
    f["readyroom_agent_reglages.lua"] = lire(os.path.join(RACINE, "readyroom_agent_reglages.lua"))
    f["envoi/readyroom_envoi.ps1"] = lire(os.path.join(RACINE, "envoi", "readyroom_envoi.ps1")) + ("# %s %s\n" % (marque, version)).encode()
    f["envoi/readyroom_maj.ps1"] = module_banc(port, schema, hotes) + ("# %s %s\n" % (marque, version)).encode()
    f["envoi/readyroom_calque.ps1"] = lire(os.path.join(RACINE, "envoi", "readyroom_calque.ps1"))       # le calque Battleground (1.4.0) : un fichier du paquet comme le module de la mise a jour
    f["envoi/readyroom_ordres.ps1"] = lire(os.path.join(RACINE, "envoi", "readyroom_ordres.ps1"))       # le canal d'ordres (1.7.0) : un fichier du paquet comme le calque
    f["envoi/readyroom_etat.ps1"] = lire(os.path.join(RACINE, "envoi", "readyroom_etat.ps1"))           # l'etat du serveur (1.8.0) : un fichier du paquet comme le canal
    if os.path.exists(os.path.join(RACINE, "envoi", "readyroom_depot.ps1")):          # le depot des missions (1.13.0), charge par le pilotage ; absent d'un arbre plus ancien
        f["envoi/readyroom_depot.ps1"] = lire(os.path.join(RACINE, "envoi", "readyroom_depot.ps1"))
    if os.path.exists(os.path.join(RACINE, "envoi", "readyroom_arret.ps1")):          # l'arret de la machine (1.14.0) ; absent d'un arbre plus ancien
        f["envoi/readyroom_arret.ps1"] = lire(os.path.join(RACINE, "envoi", "readyroom_arret.ps1"))
    if os.path.exists(os.path.join(RACINE, "envoi", "readyroom_diagnostic.ps1")):     # le rapport de diagnostic (1.10.0) ; absent d'un arbre plus ancien
        f["envoi/readyroom_diagnostic.ps1"] = lire(os.path.join(RACINE, "envoi", "readyroom_diagnostic.ps1"))
    if os.path.exists(os.path.join(RACINE, "envoi", "readyroom_pilotage.ps1")):     # le pilotage des missions (1.11.0)
        f["envoi/readyroom_pilotage.ps1"] = lire(os.path.join(RACINE, "envoi", "readyroom_pilotage.ps1"))
    f["envoi/installer_envoi.ps1"] = lire(os.path.join(RACINE, "envoi", "installer_envoi.ps1"))
    f["envoi/readyroom_envoi.exemple.json"] = lire(os.path.join(RACINE, "envoi", "readyroom_envoi.exemple.json"))
    for n in ("assistant.ps1", "noyau.ps1", "textes.ps1"):
        f["assistant/" + n] = lire(os.path.join(RACINE, "assistant", n)) + ("\n# %s\n" % version).encode("utf-8")
    f["README.md"] = ("Release %s\n" % version).encode()
    f["maj.json"] = maj_json(version, tache, chargeur, nv)
    return f


def zip_release(version, fichiers, prefixe=None, en_plus=(), sans=(), compression=zipfile.ZIP_DEFLATED):
    """L'archive ReadyRoom-Agent-<version>.zip. en_plus : [(nom complet, octets)] ajoutes tels quels (noms pieges) ; sans : fichiers retires."""
    pre = prefixe if prefixe is not None else "ReadyRoom-Agent-%s/" % version
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", compression) as z:
        for rel, o in sorted(fichiers.items()):
            if rel in sans:
                continue
            z.writestr(zipfile.ZipInfo(pre + rel, (2026, 12, 13, 0, 0, 0)), o, compress_type=compression)
        for nom, o in en_plus:
            z.writestr(zipfile.ZipInfo(nom, (2026, 12, 13, 0, 0, 0)), o, compress_type=compression)
    return b.getvalue()


class Release:
    def __init__(self, version, port, **kw):
        self.version = version
        self.fichiers = fichiers_release(version, port, **{k: v for k, v in kw.items() if k in ("tache", "chargeur", "marque", "schema", "hotes", "noyau_v")})
        zk = {k: v for k, v in kw.items() if k in ("prefixe", "en_plus", "sans")}
        self.zip = zip_release(version, self.fichiers, **zk)
        self.sha = sha(self.zip)
        self.chemin = "/depot/%s/ReadyRoom-Agent-%s.zip" % (version, version)


