# Banc de l'assistant : charge la copie du banc de assistant/ (zone PLATEFORME remplacee par les doublures) et joue une suite
# d'operations du scenario. Usage : pwsh -NoProfile -File essai_assistant.ps1 <scenario.json> <sortie.json>
param([string]$Scenario, [string]$Sortie)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$sc = Get-Content -LiteralPath $Scenario -Raw -Encoding UTF8 | ConvertFrom-Json
$assistant = Join-Path $sc.paquet 'assistant'
. (Join-Path $assistant 'textes.ps1')
. (Join-Path $assistant 'noyau.ps1')
. (Join-Path $PSScriptRoot 'doublures_planificateur.ps1')
. (Join-Path $PSScriptRoot 'fenetre_essai.ps1')

function Get-Opt {
    param($Obj, [string]$Nom, $Defaut)
    $p = $Obj.PSObject.Properties[$Nom]
    if ($null -eq $p) { return $Defaut }
    return $p.Value
}

function Convert-Resultat {
    param($R)
    return [pscustomobject]@{ Ok = $R.Ok; Refus = $R.Refus; Lignes = @($R.Lignes); Sonde = $R.Sonde }
}

$ctx = New-Contexte -Paquet $sc.paquet -Compte $sc.compte -Langue (Get-Opt $sc 'langue' 'fr')
$sorties = New-Object System.Collections.ArrayList
try {
    foreach ($op in @($sc.ops)) {
        $inst = $null
        $nomInst = Get-Opt $op 'instance' $null
        if ($null -ne $nomInst) { foreach ($i in @(Get-InstancesDcs -Ctx $ctx)) { if ($i.Nom -eq $nomInst) { $inst = $i } } }
        $r = $null
        switch ([string]$op.op) {
            'dossier' { $r = Get-DossierSavedGames -Ctx $ctx }
            'instances' { $r = @(Get-InstancesDcs -Ctx $ctx) }
            'situation' { $r = Get-Situation -Ctx $ctx }
            'etats' { $r = @(Get-Etats -Ctx $ctx -Instance $inst) }
            'adresse' { $r = ConvertTo-AdresseRoute -Ctx $ctx -Saisie ([string](Get-Opt $op 'saisie' '')) }
            'installer' { $r = Convert-Resultat (Invoke-Installation -Ctx $ctx -Instance $inst -Adresse ([string](Get-Opt $op 'adresse' '')) -Jeton ([string](Get-Opt $op 'jeton' '')) -AvecAgent ([bool](Get-Opt $op 'agent' $true)) -AvecEnvoi ([bool](Get-Opt $op 'envoi' $true)) -ToutesInstances ([bool](Get-Opt $op 'toutes' $false))) }
            'desinstaller' { if (Get-Opt $op 'etat_tenu' $false) { function Remove-EtatDossier { param($Instance) throw (New-Object System.IO.IOException('tenu')) } }
                $r = Convert-Resultat (Invoke-Desinstallation -Ctx $ctx -Instance $inst -Tache ([bool](Get-Opt $op 'tache' $true)) -Agent ([bool](Get-Opt $op 'agent' $true)) -Config ([bool](Get-Opt $op 'config' $false)) -Enregistrements ([bool](Get-Opt $op 'enregistrements' $false))) }
            'passe' { $r = Convert-Resultat (Invoke-PasseEnvoi -Ctx $ctx) }
            'tester' { $r = Convert-Resultat (Invoke-TestLiaison -Ctx $ctx) }
            'sonde' { $r = Invoke-Sonde -Ctx $ctx -Adresse ([string]$op.adresse) -Jeton ([string]$op.jeton) }
            'diagnostic' { $t = Get-Diagnostic -Ctx $ctx -Instance $inst; $r = @{ texte = $t; fichier = (Save-Diagnostic -Ctx $ctx -Texte $t) } }
            'maj_etat' { $r = Get-EtatMaj -Ctx $ctx }
            'maj_reglages_lire' { $x = Get-ReglagesMaj -Ctx $ctx; $r = @{ Mode = $x.Mode; Pilotage = $x.Pilotage } }
            'reglages_lire' { $x = Get-ReglagesMaj -Ctx $ctx; $r = @{ PilotageServeur = $x.PilotageServeur; ArretMachine = $x.ArretMachine; Mode = $x.Mode; Pilotage = $x.Pilotage } }
            'maj_reglages_ecrire' {
                if ($null -ne $op.PSObject.Properties['pilotage_serveur']) { $r = Convert-Resultat (Save-ReglagesMaj -Ctx $ctx -Mode ([string]$op.mode) -Pilotage ([bool]$op.pilotage) -PilotageServeur ([bool]$op.pilotage_serveur)) }
                else { $r = Convert-Resultat (Save-ReglagesMaj -Ctx $ctx -Mode ([string]$op.mode) -Pilotage ([bool]$op.pilotage)) }
            }
            'mettre_a_jour' { $r = Convert-Resultat (Invoke-MiseAJour -Ctx $ctx) }
            'revenir' { $r = Convert-Resultat (Invoke-RetourPrecedente -Ctx $ctx) }
            'precedente' { $r = @{ Existe = (Test-PrecedenteExiste -Ctx $ctx) } }
            'ecriture' { $r = Test-EcritureDossier -Dossier ([string]$op.dossier) }
            # version 1.3.1 : les reglages en place, visibles
            'masque' { $r = @(@($op.valeurs) | ForEach-Object { Get-JetonMasque $_ }) }
            'ligne_jeton' {
                $j = [string](Get-Opt $op 'jeton' '')
                $x = Get-LigneAideJeton -Ctx $ctx -Clair ([bool](Get-Opt $op 'clair' $false)) -Court ([bool](Get-Opt $op 'court' $false))
                $r = @{ texte = (Hide-JetonSortie $x $j); clair = (Test-ContientJeton $x $j) }
            }
            'reglages_lignes' {
                $j = [string](Get-Opt $op 'jeton' '')
                $x = @(Get-LignesReglagesEnPlace -Ctx $ctx -Clair ([bool](Get-Opt $op 'clair' $false)))
                $r = @{ lignes = @($x | ForEach-Object { Hide-JetonSortie $_ $j }); clair = (Test-ContientJeton ($x -join "`n") $j) }
            }
            'mention' { $r = Get-MentionPilotage -Ctx $ctx }
            # version 1.4.0 : le calque Battleground
            'bg_lire' { $x = Get-ReglagesBgDeBrute -Brute (Get-ReglagesMaj -Ctx $ctx).Brute; $r = @{ Actif = $x.Actif; Dossier = $x.Dossier; Coalition = $x.Coalition; Psql = $x.Psql } }
            'bg_ecrire' { $r = Convert-Resultat (Save-ReglagesBg -Ctx $ctx -Actif ([bool]$op.actif) -Dossier ([string](Get-Opt $op 'dossier' '')) -Coalition ([string](Get-Opt $op 'coalition' ''))) }
            'bg_verif' { $x = Get-VerifDossierBg -Ctx $ctx -Dossier ([string]$op.dossier) -Brute (Get-ReglagesMaj -Ctx $ctx).Brute -Instance $inst; $r = @{ ligne = $x.Ligne; config = $x.Config; serveur = $x.Serveur; psql = $x.Psql } }
            'bg_essai' { $r = Convert-Resultat (Invoke-EssaiLectureBg -Ctx $ctx -Instance $inst -Dossier ([string]$op.dossier) -Coalition ([string](Get-Opt $op 'coalition' '')) -Brute (Get-ReglagesMaj -Ctx $ctx).Brute) }
            'fenetre' {
                foreach ($texteFonction in (Import-FonctionsFenetre -Chemin (Join-Path $assistant 'assistant.ps1') -Noms $script:NomsFonctionsFenetre)) { . ([scriptblock]::Create($texteFonction)) }
                foreach ($texteFonction in (Import-FonctionsFenetre -Chemin (Join-Path $assistant 'assistant.ps1') -Noms @('Update-Fenetre'))) { . ([scriptblock]::Create($texteFonction.Replace('function Update-Fenetre', 'function Update-FenetreReelle'))) }
                $r = Invoke-EssaiFenetre -Op $op -Ctx $ctx -Chemin $sc.paquet
            }
            default { throw ('operation inconnue : ' + [string]$op.op) }
        }
        $null = $sorties.Add(@{ op = [string]$op.op; r = $r })
    }
    $final = @{ ok = $true; sorties = @($sorties); sonde = $ctx.Sonde }
}
catch {
    $final = @{ ok = $false; erreur = [string]$_.Exception.Message; ligne = [string]$_.InvocationInfo.PositionMessage; sorties = @($sorties) }
}
[System.IO.File]::WriteAllText($Sortie, (ConvertTo-Json -InputObject $final -Depth 8), (New-Object System.Text.UTF8Encoding($false)))
