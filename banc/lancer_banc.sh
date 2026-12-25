#!/usr/bin/env bash
# Rejoue toutes les portes du §7 (et celles de la version 0.1.1) et imprime le tableau.
# Usage : bash banc/lancer_banc.sh          (depuis la racine de l'archive, ou de n'importe ou)
# Necessite : lua5.1 et luac5.1 (apt install lua5.1), python3 ; pwsh pour le banc du pilotage cote agent.
set -u
ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENT="${AGENT:-$ICI/../readyroom_agent.lua}"
SORTIE="${SORTIE:-$ICI/sortie}"

command -v lua5.1  >/dev/null || { echo "lua5.1 introuvable (apt install lua5.1)"; exit 2; }
command -v luac5.1 >/dev/null || { echo "luac5.1 introuvable (apt install lua5.1)"; exit 2; }

rm -rf "$SORTIE"
mkdir -p "$SORTIE"
# les profils de l'etat rejoues avec write, close, os.rename et os.remove muets (portes.py compare aux passages ordinaires) :
# joues d'abord au meme chemin, puis ranges sous muet/, pour que les messages d'erreur soient les memes au caractere pres
mkdir -p "$SORTIE/muet"
for profil in etat etat_sans_dossier etat_eteint etat_invalide etat_sommeil etat_tard etat_pause_err etat_liste_err etat_sans_dossier_err etat_debut_err etat_muet etat_pause_absent etat_sans_dossier_absent etat_ouverture_err etat_ecriture_err etat_fermeture_err etat_modele_err etat_dossier_err etat_tout_refuse etat_persistant etat_sim_seul etat_sim_dcs etat_sim_err etat_sim_dcs_err; do
  mkdir -p "$SORTIE/$profil"
  lua5.1 "$ICI/run_banc.lua" "$AGENT" "$SORTIE/$profil" "$profil" muet || { echo "run $profil (muet) en echec"; exit 2; }
  mv "$SORTIE/$profil" "$SORTIE/muet/$profil"
done
for profil in ref pont_direct pont_muet evenements eteint panne_unite panne_collecteur deux_missions tampon paquets cfg_air_m cfg_air_cap cfg_garde decoupe_ref decoupe decoupe_zero decoupe_evenements_ref decoupe_evenements vide vide_retour sans_joueur cfg_decoupe cfg_vide decor decor_evenements decor_max decor_sans_object decor_parties decor_parties_max cfg_decor land_ref sans_land land_erreur armes_agl armes_agl_erreur renait renait_parties chargeur_noyaux chargeur_casse chargeur_absent chargeur_remplace chargeur_reglages chargeur_rappel etat etat_sans_dossier etat_eteint etat_invalide etat_sommeil etat_tard etat_pause_err etat_liste_err etat_sans_dossier_err etat_debut_err etat_muet etat_pause_absent etat_sans_dossier_absent etat_ouverture_err etat_ecriture_err etat_fermeture_err etat_modele_err etat_dossier_err etat_tout_refuse etat_persistant etat_sim_seul etat_sim_dcs etat_sim_err etat_sim_dcs_err; do
  mkdir -p "$SORTIE/$profil"
  lua5.1 "$ICI/run_banc.lua" "$AGENT" "$SORTIE/$profil" "$profil" || { echo "run $profil en echec"; exit 2; }
done
rc=0
python3 -B "$ICI/portes.py" "$AGENT" "$SORTIE" || rc=1
echo
# le pilotage des missions (1.11.0), cote hook
mkdir -p "$SORTIE/pilotage"
lua5.1 "$ICI/pilotage.lua" "$AGENT" "$SORTIE/pilotage" || rc=1
# le pilotage des missions, cote agent : le vrai script d'envoi et le vrai hook en temps reel (PowerShell 7 en plus de Lua 5.1)
if command -v "${PWSH:-pwsh}" >/dev/null; then
  echo
  python3 -B "$ICI/envoi/portes_pilotage.py" || rc=1
else
  echo "pwsh introuvable : banc envoi/portes_pilotage.py non joue"
  [ -n "${CI:-}" ] && rc=1
fi
exit $rc
