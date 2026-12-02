# Banc de l'envoi : joue installer_envoi.ps1 avec des doublures des cmdlets du planificateur (absentes hors Windows).
# Les doublures enregistrent leurs parametres ; elles n'installent rien. Usage :
#   pwsh -NoProfile -File essai_installateur.ps1 <installer_envoi.ps1> <parametres.json> <sortie.json>
# parametres.json : { "args": { "Compte": "...", "Config": "...", "Desinstaller": true }, "existe": false, "echec_sans_duree": false, "echec_autre": false }
param([string]$Installateur, [string]$ParametresJson, [string]$SortieJson)
$p = Get-Content -LiteralPath $ParametresJson -Raw | ConvertFrom-Json
$global:Appels = New-Object System.Collections.ArrayList
$global:Existe = [bool]$p.existe
$global:EchecSansDuree = [bool]$p.echec_sans_duree
$global:EchecAutre = [bool]$p.echec_autre
function Add-Appel($o) { [void]$global:Appels.Add($o) }
function Get-ScheduledTask { param($TaskName) Add-Appel @{ f = 'Get-ScheduledTask'; TaskName = $TaskName }; if ($global:Existe) { return [pscustomobject]@{ TaskName = $TaskName } }; throw 'introuvable' }
function Unregister-ScheduledTask { param($TaskName, [switch]$Confirm) Add-Appel @{ f = 'Unregister-ScheduledTask'; TaskName = $TaskName; Confirm = [bool]$Confirm } }
function New-ScheduledTaskAction { param($Execute, $Argument) return [pscustomobject]@{ f = 'Action'; Execute = $Execute; Argument = $Argument } }
function New-ScheduledTaskPrincipal { param($UserId, $LogonType, $RunLevel) return [pscustomobject]@{ f = 'Principal'; UserId = $UserId; LogonType = [string]$LogonType; RunLevel = [string]$RunLevel } }
function New-ScheduledTaskSettingsSet {
    param($MultipleInstances, $ExecutionTimeLimit, [switch]$StartWhenAvailable, [switch]$AllowStartIfOnBatteries, [switch]$DontStopIfGoingOnBatteries, [switch]$Hidden)
    return [pscustomobject]@{ f = 'Settings'; MultipleInstances = [string]$MultipleInstances; ExecutionTimeLimit = $ExecutionTimeLimit.ToString(); Hidden = [bool]$Hidden; StartWhenAvailable = [bool]$StartWhenAvailable }
}
function New-ScheduledTaskTrigger {
    param([switch]$AtStartup, [switch]$Once, $At, $RepetitionInterval, $RepetitionDuration)
    $d = $null
    if ($null -ne $RepetitionDuration) { $d = $RepetitionDuration.ToString() }
    $i = $null
    if ($null -ne $RepetitionInterval) { $i = $RepetitionInterval.ToString() }
    return [pscustomobject]@{ f = 'Trigger'; AtStartup = [bool]$AtStartup; Once = [bool]$Once; Intervalle = $i; Duree = $d }
}
function Register-ScheduledTask {
    param($TaskName, $Action, $Trigger, $Principal, $Settings, $Description, [switch]$Force)
    if ($global:EchecAutre) {
        Add-Appel @{ f = 'Register-ScheduledTask'; echec = 'autre' }
        throw 'Acces refuse (doublure)'
    }
    $sansDuree = @($Trigger | Where-Object { $_.Once -and ($null -eq $_.Duree) }).Count -gt 0
    if ($global:EchecSansDuree -and $sansDuree) {
        Add-Appel @{ f = 'Register-ScheduledTask'; echec = 'duree requise' }
        throw 'RepetitionDuration requis (doublure)'
    }
    Add-Appel @{ f = 'Register-ScheduledTask'; TaskName = $TaskName; Action = $Action; Trigger = @($Trigger); Principal = $Principal; Settings = $Settings; Force = [bool]$Force }
}
$args2 = @{}
foreach ($pr in $p.args.PSObject.Properties) { $args2[$pr.Name] = $pr.Value }
& $Installateur @args2
$code = $LASTEXITCODE
[pscustomobject]@{ code = $code; appels = @($global:Appels) } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $SortieJson -Encoding UTF8
