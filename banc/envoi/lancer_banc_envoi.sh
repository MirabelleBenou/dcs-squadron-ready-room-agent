#!/usr/bin/env bash
# Rejoue les portes de l'envoi (version 0.2.0) contre le faux serveur du banc et imprime le tableau.
# Usage : bash banc/envoi/lancer_banc_envoi.sh      (PWSH=/chemin/de/pwsh si pwsh n'est pas dans le PATH)
# Necessite : PowerShell 7 (pwsh), python3 (bibliotheque mgrs), les binaires PostgreSQL (portes_calque.py). Ne touche pas au banc de l'agent (banc/lancer_banc.sh).
set -u
ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PWSH="${PWSH:-pwsh}"
command -v "$PWSH" >/dev/null 2>&1 || [ -x "$PWSH" ] || { echo "pwsh introuvable (PWSH=/chemin/de/pwsh)"; exit 2; }
export PWSH
rc=0
python3 -B "$ICI/portes_envoi.py" || rc=1
echo
python3 -B "$ICI/portes_maj.py" || rc=1
echo
python3 -B "$ICI/portes_calque.py" || rc=1
echo
python3 -B "$ICI/portes_ordres.py" || rc=1
echo
python3 -B "$ICI/portes_etat.py" || rc=1
exit $rc
