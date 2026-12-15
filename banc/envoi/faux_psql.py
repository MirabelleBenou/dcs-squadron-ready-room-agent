#!/usr/bin/env python3
"""Banc du calque Battleground : un FAUX psql. Le script d'envoi le lance a la place de psql (bg_psql) ; il note ce qu'il a recu (arguments, variables
PG*, entree standard) dans <RR_FAUX_PSQL>/appels.jsonl, puis, selon <RR_FAUX_PSQL>/mode.json :
  {"mode": "reel", "psql": "<vrai psql>"}  rend la main au vrai psql, avec la meme entree et les memes arguments (la sortie est rendue telle quelle) ;
  {"mode": "sortie", "fichier": "<chemin>"}  ecrit le contenu de ce fichier sur la sortie standard (une lecture toute faite, sans base) ;
  {"mode": "muet"}                          ne rend jamais la main (dort 120 s) : le script doit l'arreter a 30 s ;
  {"mode": "gros"}                          ecrit plus de 2 Mio sur la sortie standard ;
  {"mode": "erreur", "texte": "..."}        ecrit ce texte sur la sortie d'erreur, code 2.
Le banc lit appels.jsonl : c'est ce qui prouve que le mot de passe n'est jamais sur la ligne de commande et qu'il est dans l'environnement de psql seul."""
import json
import os
import subprocess
import sys
import time

ctrl = os.environ.get("RR_FAUX_PSQL", "")
entree = sys.stdin.buffer.read()
if ctrl:
    pg = {k: v for k, v in os.environ.items() if k.startswith("PG")}
    ppid = os.getppid()
    try:
        env_parent = open("/proc/%d/environ" % ppid, "rb").read().split(b"\0")
        parent_a_pgpassword = any(x.startswith(b"PGPASSWORD=") for x in env_parent)
    except OSError:
        parent_a_pgpassword = None
    with open(os.path.join(ctrl, "appels.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "pg": pg, "entree": entree.decode("utf-8", "replace"), "parent_a_pgpassword": parent_a_pgpassword,
                            "pid": os.getpid()}) + "\n")
    reglage = json.load(open(os.path.join(ctrl, "mode.json"), encoding="utf-8"))
else:
    reglage = {"mode": "erreur", "texte": "faux psql sans RR_FAUX_PSQL"}
mode = reglage.get("mode")
if mode == "sortie":
    sys.stdout.buffer.write(open(reglage["fichier"], "rb").read())
    sys.stdout.buffer.flush()
    sys.exit(0)
if mode == "muet":
    time.sleep(120)
    sys.exit(0)
if mode == "gros":
    bloc = b"x" * 65536
    for _ in range(48):
        sys.stdout.buffer.write(bloc)
        sys.stdout.buffer.flush()
    sys.exit(0)
if mode == "erreur":
    sys.stderr.write(reglage.get("texte", "erreur") + "\n")
    sys.exit(2)
r = subprocess.run([reglage["psql"]] + sys.argv[1:], input=entree, capture_output=True)
sys.stdout.buffer.write(r.stdout)
sys.stdout.buffer.flush()
sys.stderr.buffer.write(r.stderr)
sys.exit(r.returncode)
