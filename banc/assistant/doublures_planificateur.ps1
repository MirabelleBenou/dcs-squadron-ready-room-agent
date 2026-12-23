# Banc de l'assistant : doublures des cmdlets du planificateur (absentes hors Windows), sur le modele de
# banc/envoi/essai_installateur.ps1. Elles n'installent rien : elles ecrivent la « tache » dans le JSON du monde
# ($env:RR_BANC_MONDE), que la doublure Get-TacheEnvoi relit, et enregistrent leurs appels dans $env:RR_BANC_APPELS.
function Set-BancTache {
    param($Tache)
    $m = Get-BancMonde
    $m.tache = $Tache
    [System.IO.File]::WriteAllText($env:RR_BANC_MONDE, (ConvertTo-Json -InputObject $m -Depth 8), (New-Object System.Text.UTF8Encoding($false)))
}

function Get-ScheduledTask {
    param($TaskName)
    $t = (Get-BancMonde).tache
    if (($null -ne $t) -and [bool]$t.Existe) { return [pscustomobject]@{ TaskName = $TaskName } }
    throw 'introuvable'
}

function Unregister-ScheduledTask {
    param($TaskName, [switch]$Confirm)
    # « passe_reelle » : le verrou du script d'envoi etait-il libre au moment du retrait ?
    $libre = $null
    $m = Get-BancMonde
    if ($null -ne $m.PSObject.Properties['passe_reelle']) {
        try { (New-Object System.IO.FileStream([string]$m.passe_reelle.verrou, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)).Dispose(); $libre = $true }
        catch { $libre = $false }
    }
    Add-BancAppel 'Unregister-ScheduledTask' @{ TaskName = $TaskName; Confirm = [bool]$Confirm; VerrouLibre = $libre }
    Set-BancTache $null
}

function New-ScheduledTaskAction { param($Execute, $Argument) return [pscustomobject]@{ f = 'Action'; Execute = $Execute; Argument = $Argument } }
function New-ScheduledTaskPrincipal { param($UserId, $LogonType, $RunLevel) return [pscustomobject]@{ f = 'Principal'; UserId = $UserId; LogonType = [string]$LogonType; RunLevel = [string]$RunLevel } }
function New-ScheduledTaskSettingsSet {
    param($MultipleInstances, $ExecutionTimeLimit, [switch]$StartWhenAvailable, [switch]$AllowStartIfOnBatteries, [switch]$DontStopIfGoingOnBatteries, [switch]$Hidden)
    return [pscustomobject]@{ f = 'Settings'; MultipleInstances = [string]$MultipleInstances; ExecutionTimeLimit = $ExecutionTimeLimit.ToString(); Hidden = [bool]$Hidden }
}
function New-ScheduledTaskTrigger {
    param([switch]$AtStartup, [switch]$Once, $At, $RepetitionInterval, $RepetitionDuration)
    return [pscustomobject]@{ f = 'Trigger'; AtStartup = [bool]$AtStartup; Once = [bool]$Once }
}

function Register-ScheduledTask {
    param($TaskName, $Action, $Trigger, $Principal, $Settings, $Description, [switch]$Force)
    Add-BancAppel 'Register-ScheduledTask' @{ TaskName = $TaskName; Execute = $Action.Execute; Argument = $Action.Argument; UserId = $Principal.UserId; LogonType = $Principal.LogonType; Force = [bool]$Force }
    Set-BancTache ([pscustomobject]@{
            Lisible = $true; Existe = $true; Etat = 'Ready'; Compte = $Principal.UserId; Connexion = $Principal.LogonType
            Execute = $Action.Execute; Arguments = $Action.Argument; DernierResultat = 267011; DernierLancement = $null; ProchainLancement = $null
        })
}
