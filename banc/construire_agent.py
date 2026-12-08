#!/usr/bin/env python3
"""Assemble les fichiers Lua de l'agent a partir de banc/src/ :
  readyroom_agent.lua              le CHARGEUR (banc/src/chargeur.lua tel quel), pose dans Scripts\\Hooks\\
  readyroom_agent_noyau.lua        le NOYAU (head + collecteur embarque + noyau), pose dans Scripts\\ReadyRoom\\
  readyroom_agent_reglages.lua     les REGLAGES (le bloc RR_DEFAUTS de head.lua, tel quel), pose dans Scripts\\ReadyRoom\\
Usage : python3 construire_agent.py [dossier_de_sortie]   (defaut : la racine du depot)"""
import pathlib, re, sys

ici = pathlib.Path(__file__).resolve().parent
src = ici / "src"
chargeur = (src / "chargeur.lua").read_text(encoding="utf-8")
head = (src / "head.lua").read_text(encoding="utf-8")
coll = (src / "collector.lua").read_text(encoding="utf-8")
hook = (src / "hook.lua").read_text(encoding="utf-8")

# Le collecteur est embarque dans [=====[ ... ]=====] puis enveloppe a l'injection dans [====[ ... ]====].
if re.search(r"\]={4,5}", coll):
    sys.exit("ERREUR : le collecteur contient un crochet fermant suivi de 4 ou 5 signes egal")
if not head.startswith("-- ====") or "local RR_DEFAUTS = {" not in head:
    sys.exit("ERREUR : en-tete inattendu")
if not chargeur.startswith("-- ===="):
    sys.exit("ERREUR : chargeur inattendu")

sortie = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ici.parent
sortie.mkdir(parents=True, exist_ok=True)
noyau = head + "local RR_COLLECTOR = [=====[\n" + coll + "]=====]\n" + hook
(sortie / "readyroom_agent.lua").write_text(chargeur, encoding="utf-8", newline="\n")
(sortie / "readyroom_agent_noyau.lua").write_text(noyau, encoding="utf-8", newline="\n")
i = head.index("local RR_DEFAUTS = {") + len("local RR_DEFAUTS = {")
j = head.index("\n}", i)
bloc = head[i:j].strip("\n")
reglages = (
    "-- ============================================================================\n"
    "-- readyroom_agent_reglages.lua  --  reglages de l'agent serveur Ready Room\n"
    "-- Dossier : <Saved Games>\\DCS.xxx\\Scripts\\ReadyRoom\\  (a cote de readyroom_agent_noyau.lua).\n"
    "-- Relu au debut de CHAQUE mission, jamais pendant une mission : un reglage change prend effet a la mission\n"
    "-- suivante, sans redemarrer DCS. Une ligne absente prend sa valeur par defaut ; une valeur invalide rend\n"
    "-- l'agent inactif pour la mission (dcs.log : 'configuration invalide').\n"
    "-- Mettre l'agent a jour ne touche pas a ce fichier.\n"
    "-- ============================================================================\n"
    "return {\n" + bloc + "\n}\n")
(sortie / "readyroom_agent_reglages.lua").write_text(reglages, encoding="utf-8", newline="\n")
print(f"{sortie}/readyroom_agent.lua : {len(chargeur.splitlines())} lignes ; readyroom_agent_noyau.lua : {len(noyau.splitlines())} lignes, collecteur {len(coll.splitlines())} lignes")
