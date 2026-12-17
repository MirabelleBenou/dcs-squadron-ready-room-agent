# Banc du calque : charge readyroom_calque.ps1 (sans l'envoi) et joue une suite d'operations de son scenario.
# Usage : pwsh -NoProfile -File essai_calque.ps1 <scenario.json> <sortie.json>
# scenario : { "module": "<chemin de readyroom_calque.ps1>", "ops": [ { "op": ..., ... } ] } ; sortie : { "ok": true, "sorties": [ ... ], "journal": [ ... ] }
param([string]$Scenario, [string]$Sortie)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$sc = Get-Content -LiteralPath $Scenario -Raw -Encoding UTF8 | ConvertFrom-Json

function Get-ErreurInterne {
    param($Ex)
    $e = $Ex
    while ($null -ne $e.InnerException) { $e = $e.InnerException }
    return $e
}
. ([string]$sc.module)
$script:Lignes = New-Object System.Collections.ArrayList
$script:CalqueJournal = { param($t) $null = $script:Lignes.Add([string]$t) }

function Get-Opt {
    param($Obj, [string]$Nom, $Defaut)
    $p = $Obj.PSObject.Properties[$Nom]
    if ($null -eq $p) { return $Defaut }
    return $p.Value
}

$sorties = New-Object System.Collections.ArrayList
try {
    foreach ($op in @($sc.ops)) {
        $r = $null
        switch ([string]$op.op) {
            'lecture' {
                $cfg = [pscustomobject]@{ BgDossier = [string]$op.bg_dossier; BgPsql = [string](Get-Opt $op 'bg_psql' '') }
                $x = Get-CalqueLecture -Cfg $cfg -Cote ([string]$op.coalition) -Candidats @($op.candidats | ForEach-Object { [string]$_ })
                $r = @{ images_n = $x.ImagesN; images_ignorees = $x.ImagesIgnorees; images_lus = $x.ImagesLus; images_motifs = $x.ImagesMotifs; ok = $x.Ok; code = $x.Code; detail = $x.Detail; objets = $x.Objets; ignores = $x.Ignores; serveur = $x.Serveur; octets = $x.Octets; compte = $x.Compte; hote = $x.Hote; port = $x.Port; base = $x.Base; json = $x.Json; fichier = $x.Fichier; fichiers = @($x.Fichiers) }
            }
            'lecture_config' {
                $x = Read-BgConfig -Dossier ([string]$op.bg_dossier) -AvecMdp ([bool](Get-Opt $op 'avec_mdp' $false)) -NomServeur ([string](Get-Opt $op 'nom_serveur' ''))
                $r = @{ ok = $x.Ok; code = $x.Code; fichier = $x.Fichier; fichiers = @($x.Fichiers); compte = $x.Compte; hote = $x.Hote; port = $x.Port; base = $x.Base; mdp = $x.Mdp; serveurs = @($x.Serveurs) }
            }
            'chemin_images' { $r = @(@($op.cas) | ForEach-Object { Test-BgCheminImages -Chemin ([string]$_.chemin) -Windows ([bool]$_.windows) }) }
            'adresse_base' {
                $x = ConvertFrom-BgAdresseBase -Adresse ([string]$op.adresse)
                if ($null -eq $x) { $r = $null } else { $r = @{ compte = $x.Compte; mdp = $x.Mdp; hote = $x.Hote; port = $x.Port; base = $x.Base } }
            }
            'mgrs' { $r = @(@($op.valeurs) | ForEach-Object { $ll = ConvertFrom-Mgrs -Texte ([string]$_); if ($null -eq $ll) { $null } else { , @($ll) } }) }
            'heure' { $r = @(@($op.valeurs) | ForEach-Object { ConvertTo-CalqueHeureUtc ([string]$_) }) }
            'nom_serveur' {
                $x = Get-CalqueNomServeurDcs -Candidats @($op.candidats | ForEach-Object { [string]$_ })
                $r = @{ ok = $x.Ok; nom = $x.Nom; fichier = $x.Fichier; motif = $x.Motif }
            }
            'candidats' { $r = @(Get-CalqueCandidatsServeur -Dossier ([string]$op.dossier) -SavedGames ([string](Get-Opt $op 'saved_games' ''))) }
            'registre' {
                $liste = @($op.installations)
                $script:Doublure = $liste
                function Get-CalqueInstallationsRegistre { return @($script:Doublure | ForEach-Object { [pscustomobject]@{ Nom = [string]$_.Nom; Base = [string]$_.Base; Version = [string]$_.Version } }) }
                $r = Find-CalquePsql -Configure ([string](Get-Opt $op 'configure' ''))
            }
            'adresse' { $r = Get-CalqueAdresse -AdresseRrlog ([string]$op.adresse) }
            'json' { $r = ConvertTo-CalqueJson ([ordered]@{ a = 1; b = @('x', "y`"z\`n"); c = $null; d = [ordered]@{ e = $true; f = 0.5 }; g = @() }) }
            default { throw ('operation inconnue : ' + [string]$op.op) }
        }
        $null = $sorties.Add(@{ op = [string]$op.op; r = $r })
    }
    $final = @{ ok = $true; sorties = @($sorties); journal = @($script:Lignes) }
}
catch {
    $final = @{ ok = $false; erreur = [string]$_.Exception.Message; ligne = [string]$_.InvocationInfo.PositionMessage; sorties = @($sorties); journal = @($script:Lignes) }
}
[System.IO.File]::WriteAllText($Sortie, (ConvertTo-Json -InputObject $final -Depth 12), (New-Object System.Text.UTF8Encoding($false)))
