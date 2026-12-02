# Banc de l'assistant : la preference de langue (ReadyRoom_Assistant.json), fonctions de noyau.ps1 isolees.
# Usage : pwsh -NoProfile -File essai_langue.ps1 <dossier assistant du faux paquet> <dossier de travail> ; rend un JSON sur la sortie.
param([string]$Assistant, [string]$Dossier)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
. (Join-Path $Assistant 'textes.ps1')
. (Join-Path $Assistant 'noyau.ps1')

function Reset-Fichier {
    param($Contenu)
    $chemin = Get-CheminPreferences -Paquet $Dossier
    if ($null -eq $Contenu) { if ([System.IO.File]::Exists($chemin)) { [System.IO.File]::Delete($chemin) } }
    else { [System.IO.File]::WriteAllText($chemin, $Contenu, (New-Object System.Text.UTF8Encoding($false))) }
}

$r = @{}
$chemin = Get-CheminPreferences -Paquet $Dossier
$r.nom = [System.IO.Path]::GetFileName($chemin)

Reset-Fichier $null
$r.absent = Get-LangueChoisie -Paquet $Dossier

$r.ecrit_en = Save-LangueChoisie -Paquet $Dossier -Langue 'en'
$r.contenu_en = [System.IO.File]::ReadAllText($chemin)
$r.octets_en = [System.IO.File]::ReadAllBytes($chemin).Length
$r.lu_en = Get-LangueChoisie -Paquet $Dossier
$r.ecrit_fr = Save-LangueChoisie -Paquet $Dossier -Langue 'fr'
$r.contenu_fr = [System.IO.File]::ReadAllText($chemin)
$r.lu_fr = Get-LangueChoisie -Paquet $Dossier

# le fichier est du JSON : un lecteur ordinaire y retrouve la langue
$r.json_langue = [string](ConvertFrom-Json -InputObject $r.contenu_fr).langue

# illisible : jamais une exception, une chaine vide
$ill = @{}
foreach ($cas in @(@('accolade', '{pas du json'), @('vide', ''), @('autre_langue', '{"langue":"de"}'), @('liste', '[1,2]'), @('nombre', '5'), @('sans_cle', '{"autre":"en"}'), @('nul', '{"langue":null}'), @('texte_fou', ('binaire ' + [string][char]1 + [string][char]0)))) {
    Reset-Fichier $cas[1]
    $ill[$cas[0]] = Get-LangueChoisie -Paquet $Dossier
}
$r.illisible = $ill

# le contexte : -Langue prime, puis le fichier, puis Windows
Reset-Fichier '{"langue":"en"}'
$r.ctx_fichier_en = (New-Contexte -Paquet $Dossier -Compte 'S\u' -Langue '').Langue
$r.ctx_force_fr = (New-Contexte -Paquet $Dossier -Compte 'S\u' -Langue 'fr').Langue
Reset-Fichier '{"langue":"fr"}'
$r.ctx_fichier_fr = (New-Contexte -Paquet $Dossier -Compte 'S\u' -Langue '').Langue
$r.ctx_force_en = (New-Contexte -Paquet $Dossier -Compte 'S\u' -Langue 'en').Langue
Reset-Fichier '{pas du json'
$r.ctx_illisible = (New-Contexte -Paquet $Dossier -Compte 'S\u' -Langue '').Langue
Reset-Fichier $null
$r.ctx_absent = (New-Contexte -Paquet $Dossier -Compte 'S\u' -Langue '').Langue
$r.windows = Get-LangueWindows

# ecriture impossible ou langue invalide : $false, sans exception, rien d'ecrit
$r.ecrit_dossier_absent = Save-LangueChoisie -Paquet ([System.IO.Path]::Combine($Dossier, 'nexiste', 'pas')) -Langue 'en'
Reset-Fichier '{"langue":"fr"}'
$r.ecrit_invalide = Save-LangueChoisie -Paquet $Dossier -Langue 'de'
$r.apres_invalide = [System.IO.File]::ReadAllText($chemin)
$r.paquet_vide_lu = Get-LangueChoisie -Paquet ''
$r.paquet_vide_ecrit = Save-LangueChoisie -Paquet '' -Langue 'en'
Reset-Fichier $null

ConvertTo-Json -InputObject $r -Depth 4
