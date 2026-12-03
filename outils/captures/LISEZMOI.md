# Captures de l'assistant (README)

Les deux images de `docs/captures/` (`assistant-fr.png`, `assistant-en.png`) sont fabriquées par la vraie fenêtre de
l'assistant (Windows PowerShell 5.1) sur une machine Windows de GitHub, dans l'état « tout est en ordre » ; rien n'est retouché.

Régénérer : lancer l'action **Captures** (onglet Actions, « Run workflow », ou tout push d'une branche `lot/**` qui touche
`assistant/` ou `outils/captures/`), télécharger l'artefact `captures-assistant`, copier les deux PNG dans `docs/captures/`
(sans le `.log`), les regarder, commiter.

Le monde est fictif (`preparer_monde.ps1`) : compte `DCS-SERVER\dcs`, paquet `C:\ReadyRoom-Agent-RRA-V1.0.0`, instance
`DCS.server`. Seuls sont doublés la zone PLATEFORME de `noyau.ps1` (par `banc/assistant/doublures.ps1`) et le réseau de la
sonde (`doublure_sonde.ps1`), dans la copie de `noyau.ps1` du faux paquet ; `assistant.ps1` est celui du dépôt, sans
modification. `capturer_assistant.ps1` charge la fenêtre, clique « Tester la liaison », photographie, ferme.
