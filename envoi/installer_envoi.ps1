<#
installer_envoi.ps1 -- v1.4.0 -- 15 decembre 2026
Enregistre (ou retire) la tache planifiee Windows "ReadyRoom - envoi", qui lance readyroom_envoi.ps1 au demarrage de
Windows puis toutes les 5 minutes. A lancer UNE FOIS, dans un PowerShell ouvert EN ADMINISTRATEUR, depuis le dossier ou
vous avez pose envoi\ :

    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer_envoi.ps1 -Compte <DOMAINE\compte>
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer_envoi.ps1 -Desinstaller

  -Compte        OBLIGATOIRE : le compte Windows qui fait tourner DCS (pas de valeur par defaut). La tache s'execute avec
                 ce compte, en S4U : sans session ouverte, sans fenetre (aucune console ne vole le focus a DCS), sans mot de passe stocke.
  -Config        chemin de la configuration (par defaut : readyroom_envoi.json a cote de ce script).
  -Desinstaller  retire la tache. Ne supprime aucun fichier.

Ce script ne touche a rien d'autre : ni strategie de groupe, ni pare-feu, ni DCS. L'envoi a l'extinction de Windows ne
s'installe pas par script : voir la notice (gpedit.msc).
Codes de sortie : 0 fait ; 2 configuration ou parametre refuse (-Compte absent) : rien n'est installe ; 1 echec (droits, planificateur).
Fichier en ASCII pur (Windows PowerShell 5.1 lit un fichier sans BOM dans la page de code du systeme).
#>
[CmdletBinding()]
param(
    [string]$Config,
    [string]$Compte,
    [switch]$Desinstaller
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$NomTache = 'ReadyRoom - envoi'
$RevisionTache = 1      # la revision de la tache enregistree par ce script : maj.json (cle tache) la porte aussi ; elle change quand la tache change
$DossierEnvoi = $PSScriptRoot
if ([string]::IsNullOrEmpty($DossierEnvoi)) { $DossierEnvoi = Split-Path -Parent $MyInvocation.MyCommand.Path }
$ScriptEnvoi = Join-Path $DossierEnvoi 'readyroom_envoi.ps1'

# ------------------------------------------------------------------ configuration (meme texte dans readyroom_envoi.ps1)
function Get-ConfigurationEnvoi {
    param([string]$Chemin)
    # Rend l'objet de configuration, ou leve une erreur. Aucun message ne reprend une valeur de la configuration.
    if ([string]::IsNullOrEmpty($Chemin)) { throw 'configuration refusee : aucun fichier indique' }
    $Chemin = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Chemin)
    if (-not [System.IO.File]::Exists($Chemin)) { throw 'configuration refusee : fichier absent' }
    try { $texte = [System.IO.File]::ReadAllText($Chemin, (New-Object System.Text.UTF8Encoding($false))) }
    catch { throw 'configuration refusee : fichier illisible' }
    try { $c = ConvertFrom-Json -InputObject $texte }
    catch { throw 'configuration refusee : JSON invalide' }
    if (($null -eq $c) -or ($c -isnot [System.Management.Automation.PSCustomObject])) { throw 'configuration refusee : le JSON n est pas un objet' }

    $res = @{}
    foreach ($cle in 'adresse', 'jeton', 'dossier') {
        $p = $c.PSObject.Properties[$cle]
        if ($null -eq $p) { throw ('configuration refusee : cle obligatoire manquante : ' + $cle) }
        if (($p.Value -isnot [string]) -or ($p.Value.Trim().Length -eq 0)) { throw ('configuration refusee : valeur hors type ou vide : ' + $cle) }
        $res[$cle] = $p.Value.Trim()
    }

    $a = $res['adresse']
    $u = $null
    if (-not [System.Uri]::TryCreate($a, [System.UriKind]::Absolute, [ref]$u)) { throw 'configuration refusee : adresse invalide' }
    $https = ($u.Scheme -eq 'https') -and ($a -match '^https://[^/?#@\s]+([/?#]|$)') -and ($u.Host.Length -gt 0)
    $banc = ($u.Scheme -eq 'http') -and ($a -match '^http://(127\.0\.0\.1|localhost):[0-9]+([/?#]|$)') -and (($u.Host -eq '127.0.0.1') -or ($u.Host -eq 'localhost'))
    if ((-not $https) -and (-not $banc)) { throw 'configuration refusee : l adresse doit commencer par https://' }
    if ($u.UserInfo.Length -gt 0) { throw 'configuration refusee : adresse avec identifiants' }

    if ($res['jeton'] -notmatch '^[\x21-\x7E]+$') { throw 'configuration refusee : jeton : caracteres non admis' }

    $d = $res['dossier']
    if ([System.IO.Path]::DirectorySeparatorChar -eq '\') {
        $absolu = ($d -match '^[A-Za-z]:[\\/]') -or ($d -match '^\\\\[^\\/]+[\\/][^\\/]+')
    }
    else {
        $absolu = $d.StartsWith('/')
    }
    if (-not $absolu) { throw 'configuration refusee : dossier : chemin absolu exige' }
    if (-not [System.IO.Directory]::Exists($d)) { throw 'configuration refusee : dossier absent' }

    $nombres = @{ 'purge_jours' = 30.0; 'stable_min' = 15.0; 'borne_extinction_s' = 90.0 }
    foreach ($cle in @($nombres.Keys)) {
        $p = $c.PSObject.Properties[$cle]
        if ($null -ne $p) {
            $v = $p.Value
            $estNombre = ($v -is [int]) -or ($v -is [long]) -or ($v -is [double]) -or ($v -is [decimal])
            if (-not $estNombre) { throw ('configuration refusee : valeur hors type : ' + $cle) }
            if ($v -le 0) { throw ('configuration refusee : valeur hors limite : ' + $cle) }
            $nombres[$cle] = [double]$v
        }
    }
    # saved_games (facultatif, version 1.1.0) : la racine Saved Games, chemin absolu d'un dossier existant
    $sg = ''
    $p = $c.PSObject.Properties['saved_games']
    if ($null -ne $p) {
        if (($p.Value -isnot [string]) -or ($p.Value.Trim().Length -eq 0)) { throw 'configuration refusee : valeur hors type ou vide : saved_games' }
        $s = $p.Value.Trim()
        if ([System.IO.Path]::DirectorySeparatorChar -eq '\') {
            $absoluS = ($s -match '^[A-Za-z]:[\\/]') -or ($s -match '^\\\\[^\\/]+[\\/][^\\/]+')
        }
        else {
            $absoluS = $s.StartsWith('/')
        }
        if (-not $absoluS) { throw 'configuration refusee : saved_games : chemin absolu exige' }
        if (-not [System.IO.Directory]::Exists($s)) { throw 'configuration refusee : saved_games : dossier absent' }
        $sg = $s
    }
    # maj_mode et maj_pilotage (facultatifs, version 1.3.0) : les reglages locaux de la mise a jour ; une valeur hors forme vaut le defaut
    # (prevenir, sans pilotage) : la mise a jour ne bloque jamais l'envoi
    $majMode = 'prevenir'
    $p = $c.PSObject.Properties['maj_mode']
    if (($null -ne $p) -and ($p.Value -is [string]) -and (($p.Value -ceq 'prevenir') -or ($p.Value -ceq 'automatique'))) { $majMode = [string]$p.Value }
    $majPilotage = $false
    $p = $c.PSObject.Properties['maj_pilotage']
    if (($null -ne $p) -and ($p.Value -is [bool])) { $majPilotage = [bool]$p.Value }
    # ordres et etat (facultatifs, versions 1.7.0 et 1.8.0) : le canal d'ordres et l'etat du serveur, permis de base depuis la 1.9.0 (cle absente = true) ;
    # une cle presente est respectee ; une valeur hors forme vaut false : quelqu'un a voulu ecrire un reglage, on ne devine pas
    $ordres = $true
    $p = $c.PSObject.Properties['ordres']
    if ($null -ne $p) { $ordres = ($p.Value -is [bool]) -and [bool]$p.Value }
    $etat = $true
    $p = $c.PSObject.Properties['etat']
    if ($null -ne $p) { $etat = ($p.Value -is [bool]) -and [bool]$p.Value }
    # pilotage_serveur (facultatif, version 1.9.0) : la case "Piloter le serveur depuis la Ready Room" ; absente ou hors forme vaut false
    $pilotageServeur = $false
    $p = $c.PSObject.Properties['pilotage_serveur']
    if (($null -ne $p) -and ($p.Value -is [bool])) { $pilotageServeur = [bool]$p.Value }
    # arret_machine (facultatif, version 1.14.0) : la case "Arreter la machine depuis la Ready Room" ; absente ou hors forme vaut false ; elle ne vaut
    # qu'avec pilotage_serveur
    $arretMachine = $false
    $p = $c.PSObject.Properties['arret_machine']
    if (($null -ne $p) -and ($p.Value -is [bool])) { $arretMachine = $pilotageServeur -and [bool]$p.Value }
    # bg_actif, bg_dossier, bg_coalition et bg_psql (facultatifs, version 1.4.0) : le calque Battleground, eteint par defaut ; une valeur hors forme vaut le defaut
    # (calque eteint, rien ne part) : le calque ne refuse jamais la configuration. bg_dossier et bg_psql : des chemins absolus.
    $bgActif = $false
    $p = $c.PSObject.Properties['bg_actif']
    if (($null -ne $p) -and ($p.Value -is [bool])) { $bgActif = [bool]$p.Value }
    $bgDossier = ''
    $p = $c.PSObject.Properties['bg_dossier']
    if (($null -ne $p) -and ($p.Value -is [string]) -and ($p.Value.Trim().Length -gt 0)) {
        $b = $p.Value.Trim()
        if ([System.IO.Path]::DirectorySeparatorChar -eq '\') { $absoluB = ($b -match '^[A-Za-z]:[\\/]') -or ($b -match '^\\\\[^\\/]+[\\/][^\\/]+') } else { $absoluB = $b.StartsWith('/') }
        if ($absoluB) { $bgDossier = $b }
    }
    $bgCoalition = ''
    $p = $c.PSObject.Properties['bg_coalition']
    if (($null -ne $p) -and ($p.Value -is [string]) -and (($p.Value -ceq 'blue') -or ($p.Value -ceq 'red'))) { $bgCoalition = [string]$p.Value }
    $bgPsql = ''
    $p = $c.PSObject.Properties['bg_psql']
    if (($null -ne $p) -and ($p.Value -is [string]) -and ($p.Value.Trim().Length -gt 0)) {
        $b = $p.Value.Trim()
        if ([System.IO.Path]::DirectorySeparatorChar -eq '\') { $absoluB = ($b -match '^[A-Za-z]:[\\/]') -or ($b -match '^\\\\[^\\/]+[\\/][^\\/]+') } else { $absoluB = $b.StartsWith('/') }
        if ($absoluB) { $bgPsql = $b }
    }
    return [pscustomobject]@{
        Adresse     = $a
        Jeton       = $res['jeton']
        Dossier     = $d
        SavedGames  = $sg
        PurgeJours  = $nombres['purge_jours']
        StableMin   = $nombres['stable_min']
        BorneS      = $nombres['borne_extinction_s']
        MajMode     = $majMode
        MajPilotage = $majPilotage
        Ordres      = $ordres
        Etat        = $etat
        PilotageServeur = $pilotageServeur
        ArretMachine = $arretMachine
        BgActif     = $bgActif
        BgDossier   = $bgDossier
        BgCoalition = $bgCoalition
        BgPsql      = $bgPsql
    }
}

# ------------------------------------------------------------------ droits
function Test-Administrateur {
    # vrai / faux ; $null si Windows ne le dit pas (le planificateur refusera alors lui-meme, avec son message)
    try {
        $id = [System.Security.Principal.WindowsIdentity]::GetCurrent()
        $pr = New-Object System.Security.Principal.WindowsPrincipal($id)
        return $pr.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
    }
    catch { return $null }
}

if ((Test-Administrateur) -eq $false) {
    Write-Host 'Ce script doit etre lance dans un PowerShell ouvert en administrateur (clic droit sur PowerShell, "Executer en tant qu administrateur"). Rien n a ete fait.'
    exit 1
}

# ------------------------------------------------------------------ desinstaller
if ($Desinstaller) {
    try {
        $existe = $null
        try { $existe = Get-ScheduledTask -TaskName $NomTache }
        catch { $existe = $null }
        if ($null -eq $existe) {
            Write-Host ('La tache "' + $NomTache + '" n existe pas : rien a retirer.')
            exit 0
        }
        Unregister-ScheduledTask -TaskName $NomTache -Confirm:$false
        Write-Host ('La tache "' + $NomTache + '" est retiree. Aucun fichier n a ete supprime.')
        exit 0
    }
    catch {
        Write-Host ('Echec du retrait de la tache : ' + $_.Exception.Message)
        exit 1
    }
}

# ------------------------------------------------------------------ installer
if ([string]::IsNullOrWhiteSpace($Compte)) {
    Write-Host 'Indiquez le compte Windows qui fait tourner DCS : -Compte <DOMAINE\compte> (ou .\compte). Rien n a ete installe.'
    exit 2
}
if ([string]::IsNullOrEmpty($Config)) { $Config = Join-Path $DossierEnvoi 'readyroom_envoi.json' }
$configPerso = $PSBoundParameters.ContainsKey('Config')

if (-not [System.IO.File]::Exists($ScriptEnvoi)) {
    Write-Host ('readyroom_envoi.ps1 est introuvable a cote de ce script (' + $DossierEnvoi + '). Rien n a ete installe.')
    exit 1
}
try { $cfg = Get-ConfigurationEnvoi -Chemin $Config }
catch {
    Write-Host ($_.Exception.Message)
    Write-Host 'Corrigez readyroom_envoi.json (voir readyroom_envoi.exemple.json) puis relancez. Rien n a ete installe.'
    exit 2
}


$arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $ScriptEnvoi + '"'
if ($configPerso) { $arguments += ' -Config "' + $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Config) + '"' }

try {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments
    $principal = New-ScheduledTaskPrincipal -UserId $Compte -LogonType S4U -RunLevel Limited
    $reglages = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden

    # Deux declencheurs : au demarrage, puis toutes les 5 min sans fin. Selon la version de Windows, la repetition sans fin
    # s'ecrit sans duree (Windows 10, Server 2016 et suivants) ou avec une duree maximale : on essaie dans cet ordre.
    $durees = @($null, [TimeSpan]::MaxValue, (New-TimeSpan -Days 7300))
    $fait = $false
    $premiere = $null
    foreach ($duree in $durees) {
        try {
            $demarrage = New-ScheduledTaskTrigger -AtStartup
            if ($null -eq $duree) {
                $periodique = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
            }
            else {
                $periodique = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration $duree
            }
            $null = Register-ScheduledTask -TaskName $NomTache -Action $action -Trigger @($demarrage, $periodique) -Principal $principal -Settings $reglages -Description 'Envoi des enregistrements ReadyRoom (.rrlog) vers la Ready Room. Installee par installer_envoi.ps1.' -Force
            $fait = $true
            break
        }
        catch {
            if ($null -eq $premiere) { $premiere = $_ }
            # on ne reessaie que sur une erreur de duree (le nom Duration reste le meme dans un Windows traduit) ;
            # toute autre erreur arrete l'installation, et c'est la premiere erreur qui s'affiche
            if ($_.Exception.Message -notmatch '(?i)Duration') { break }
        }
    }
    if (-not $fait) { throw $premiere }
}
catch {
    Write-Host ('Echec de l enregistrement de la tache : ' + $_.Exception.Message)
    Write-Host 'Verifiez que PowerShell est ouvert en administrateur et que le compte indique peut ouvrir une session de traitement par lots (S4U).'
    exit 1
}

Write-Host ('La tache "' + $NomTache + '" est enregistree : compte ' + $Compte + ', au demarrage puis toutes les 5 minutes, sans fenetre.')
Write-Host ('Ce compte (' + $Compte + ') doit pouvoir ecrire dans ' + $DossierEnvoi + ' (journal, verrou) et dans ' + $cfg.Dossier + ' (marqueurs, suppressions) : c''est lui qui fait tourner DCS.')
Write-Host ('Journal : ' + (Join-Path $DossierEnvoi 'readyroom_envoi.log') + ' ; marqueurs : a cote des .rrlog.')
exit 0
