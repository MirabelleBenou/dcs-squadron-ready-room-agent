#!/usr/bin/env python3
"""Assemble readyroom_agent.lua a partir de banc/src/ (head + collecteur embarque + hook).
Usage : python3 construire_agent.py [sortie]   (defaut : ../readyroom_agent.lua)"""
import pathlib, re, sys

ici = pathlib.Path(__file__).resolve().parent
src = ici / "src"
head = (src / "head.lua").read_text(encoding="utf-8")
coll = (src / "collector.lua").read_text(encoding="utf-8")
hook = (src / "hook.lua").read_text(encoding="utf-8")

# Le collecteur est embarque dans [=====[ ... ]=====] puis enveloppe a l'injection dans [====[ ... ]====].
if re.search(r"\]={4,5}", coll):
    sys.exit("ERREUR : le collecteur contient un crochet fermant suivi de 4 ou 5 signes egal")
if not head.startswith("-- ====") or "RR_CONFIG = {" not in head:
    sys.exit("ERREUR : en-tete inattendu")

sortie = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ici.parent / "readyroom_agent.lua"
texte = head + "local RR_COLLECTOR = [=====[\n" + coll + "]=====]\n" + hook
sortie.write_text(texte, encoding="utf-8", newline="\n")
print(f"{sortie} : {len(texte.splitlines())} lignes, collecteur {len(coll.splitlines())} lignes")
