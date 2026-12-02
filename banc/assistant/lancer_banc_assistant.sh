#!/usr/bin/env bash
# Rejoue les portes de l'assistant (versions 0.2.1 à 0.2.3) et imprime le tableau.
# Usage : PWSH=/chemin/de/pwsh bash banc/assistant/lancer_banc_assistant.sh      (pwsh doit etre dans le PATH sinon)
# Necessite : PowerShell 7 (pwsh), python3. Ne touche ni au banc de l'agent ni au banc de l'envoi.
set -u
ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PWSH="${PWSH:-pwsh}"
command -v "$PWSH" >/dev/null 2>&1 || [ -x "$PWSH" ] || { echo "pwsh introuvable (PWSH=/chemin/de/pwsh)"; exit 2; }
export PWSH
exec python3 -B "$ICI/portes_assistant.py"
