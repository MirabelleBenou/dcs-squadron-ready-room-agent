# Banc du rapport de diagnostic (1.10.0) : readyroom_diagnostic.ps1 joue seul. Usage :
#   pwsh -NoProfile -File essai_diag.ps1 <scenario.json> <sortie.json>
# Le scenario : { mode : "rapport" | "filtre" | "lignes" (les lignes de dcs.log seules, borne de temps duree_s) | "versions" ; paquet ; racine ; ... }. La tache planifiee est une doublure (cle tache).
param([string]$Scenario, [string]$Sortie)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$sc = Get-Content -LiteralPath $Scenario -Raw -Encoding UTF8 | ConvertFrom-Json

# la fonction que readyroom_envoi.ps1 (ou assistant\noyau.ps1) fournit au module, reprise de son texte
function Import-Fonctions {
    param([string]$Fichier, [string[]]$Noms)
    $jetons = $null; $erreurs = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($Fichier, [ref]$jetons, [ref]$erreurs)
    foreach ($nom in $Noms) {
        $f = $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $args[0].Name -eq $nom }, $true)[0]
        . ([ScriptBlock]::Create(($f.Extent.Text -replace ('\Afunction\s+' + [regex]::Escape($nom)), ('function script:' + $nom))))
    }
}
Import-Fonctions -Fichier (Join-Path $sc.paquet 'envoi/readyroom_envoi.ps1') -Noms @('Get-ErreurInterne')

$res = @{ erreur = '' }
if ($sc.mode -eq 'versions') {
    . (Join-Path $sc.paquet 'envoi/readyroom_maj.ps1')
    Import-Fonctions -Fichier (Join-Path $sc.racine 'assistant/noyau.ps1') -Noms @('Compare-Versions')
    $neuve = ConvertFrom-VersionRelease -Texte 'RRA-V1.10.0'
    $vieille = ConvertFrom-VersionRelease -Texte 'RRA-V1.9.0'
    $d = Get-MajDecision -Installee $vieille -Reponse ([pscustomobject]@{ Version = 'RRA-V1.10.0'; Sha256 = ('0' * 64); Mode = $null; Maintenant = $false }) -ModeLocal 'automatique' -Pilotage $false -EtatPrecedent $null
    $r = Get-MajDecision -Installee $neuve -Reponse ([pscustomobject]@{ Version = 'RRA-V1.9.0'; Sha256 = ('0' * 64); Mode = $null; Maintenant = $false }) -ModeLocal 'automatique' -Pilotage $false -EtatPrecedent $null
    $res.ordre = $neuve.CompareTo($vieille)
    $res.maj = $d.Action
    $res.retour = $r.Action
    $res.assistant = Compare-Versions -A '1.10.0' -B '1.9.0'
}
else {
    if ($null -ne $sc.PSObject.Properties['tache'] -and $null -ne $sc.tache) {
        $script:DoublureTache = $sc.tache
        function global:Get-ScheduledTask {
            [CmdletBinding()] param($TaskName)
            $t = $script:DoublureTache
            return [pscustomobject]@{ State = 'Ready'; Principal = [pscustomobject]@{ UserId = $t.compte; LogonType = 'S4U' }; Actions = @([pscustomobject]@{ Execute = 'powershell.exe'; Arguments = $t.arguments }) }
        }
        function global:Get-ScheduledTaskInfo {
            [CmdletBinding()] param($TaskName)
            return [pscustomobject]@{ LastTaskResult = 267009; LastRunTime = [DateTime]::new(2026, 12, 24, 8, 0, 0, [DateTimeKind]::Utc); NextRunTime = [DateTime]::new(1999, 1, 1) }
        }
    }
    $module = Join-Path $sc.paquet 'envoi/readyroom_diagnostic.ps1'
    $chrono = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        # comme le canal : le module est charge dans la portee de la fonction qui s'en sert
        function Invoke-Essai {
            . $module
            if ($sc.mode -eq 'filtre') {
                return @(foreach ($t in @($sc.textes)) { Protect-DiagTexte -Texte $t -Jetons @($sc.jetons) -Hote $sc.hote -Comptes @($sc.comptes) -Profils @($sc.profils) })
            }
            if ($sc.mode -eq 'lignes') {
                $script:DiagDureeS = $sc.duree_s
                $b = New-DiagBloc 'x'
                Add-DiagLignesReadyRoom -Bloc $b -Chemin $sc.log -Chrono ([System.Diagnostics.Stopwatch]::StartNew())
                return @($b.Lignes)
            }
            return Get-DiagRapport -Paquet $sc.paquet -Config $sc.config -Journal $sc.journal -Origine 'order' -Comptes @($sc.comptes) -Profils @($sc.profils)
        }
        $res.texte = Invoke-Essai
    }
    catch { $res.erreur = [string]$_.Exception.Message }
    $res.secondes = $chrono.Elapsed.TotalSeconds
}
[System.IO.File]::WriteAllText($Sortie, (ConvertTo-Json -InputObject $res -Depth 3))
