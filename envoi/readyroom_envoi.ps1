<#
readyroom_envoi.ps1 -- v1.14.0 -- 31 decembre 2026
Envoi des enregistrements .rrlog a la Ready Room. SCRIPT A PART de l'agent : le hook (readyroom_agent.lua) reste sans reseau.

Ce que fait ce script, et rien d'autre :
  - lit le dossier des .rrlog (parametre "dossier" de la configuration), sans sous-dossier, et, s'il a la forme
    <racine Saved Games>\<instance>\Logs\ReadyRoom (ou si "saved_games" donne la racine), le dossier Logs\ReadyRoom de chaque
    autre instance de la racine (sous-dossiers directs, ni lien ni jonction, 32 au plus) ;
  - poste chaque fichier fini (derniere ligne F, ou plus ecrit depuis stable_min minutes et que personne ne l'ecrit), compresse (gzip), en HTTPS, a l'adresse de la configuration, avec le jeton du serveur ;
  - pose, a cote de chaque .rrlog traite, un petit marqueur (.envoye, .sansjoueur ou .refuse) ;
  - supprime, apres "purge_jours" jours, les .rrlog dont le marqueur est vieux, et ces marqueurs.
Il n'ecrit ailleurs que son journal, son verrou et, depuis la 1.9.0, le signal de cession (a cote de lui). Aucun autre appel reseau, aucun code telecharge.
Version 1.3.0 : a la fin d'une passe (au plus une fois par heure, et apres toute passe qui a poste un .rrlog), il demande a la Ready Room
quelle version de l'agent est designee ; il ne telecharge et n'installe qu'une release officielle (adresse construite par le code, SHA-256
donne par la Ready Room), selon les reglages locaux maj_mode et maj_pilotage : tout cela est dans readyroom_maj.ps1 (voir la notice).
Il n'ecrit alors aussi que sous <paquet>\maj\ et les fichiers de l'agent.
Version 1.4.0 : si le calque Battleground est active (bg_actif, eteint par defaut), apres les .rrlog et avant la mise a jour (mode periodique seulement),
il lit les dessins de DCS Battleground dans la base de DCSServerBot (psql, en lecture seule), les convertit et les envoie a la Ready Room, a
l'adresse de la configuration dont le dernier segment rrlog devient battleground : tout cela est dans readyroom_calque.ps1. Il n'ecrit alors aussi que
calque\etat.json (a cote de lui). Une panne du calque est une ligne au journal et rien d'autre.
Version 1.7.0 : sauf si la cle ordres le coupe (absente = true depuis la 1.9.0), apres la mise a jour (mode periodique seulement),
il attend les ordres de la Ready Room (envoyer les enregistrements, consulter la mise a jour, donner la version) jusqu'a 4 min 30 s apres son depart,
puis s'arrete : tout cela est dans readyroom_ordres.ps1. Il n'ecrit alors rien de plus. Une panne du canal est une ligne au journal et rien d'autre.
Version 1.8.0 : sauf si la cle etat le coupe (absente = true depuis la 1.9.0), au depart du passage periodique il dit a la Ready Room, pour chaque instance DCS
ou l'agent est installe, si une mission tourne (puis a chaque changement pendant le canal) : tout cela est dans readyroom_etat.ps1. Il cree alors <instance>\Logs\ReadyRoom\etat (l'interrupteur du hook),
et le retire quand la cle etat est coupee. Une panne de l'etat est une ligne au journal et rien d'autre.
Version 1.9.0 : la case " Piloter le serveur depuis la Ready Room " (cle pilotage_serveur, eteinte par defaut) est annoncee a la Ready Room et ne declenche rien.
Le canal cede la main : une passe d'extinction qui trouve le verrou tenu pose readyroom_envoi.ceder et le reprend (15 s au plus) ; le canal qui voit ce signal
se ferme. Le signal est efface par qui obtient le verrou.
Version 1.10.0 : le canal sait envoyer un rapport de diagnostic en lecture seule (readyroom_diagnostic.ps1), et l'etat d'une instance inconnue dit sa cause.
Version 1.11.0 : la case " Piloter le serveur depuis la Ready Room " agit sur les missions (charger, relancer, pause, reprise, arret, avec preavis) : tout cela est
dans readyroom_pilotage.ps1, charge au passage periodique quand elle est cochee. Il cree alors <instance>\Logs\ReadyRoom\commande (l'interrupteur du hook),
y ecrit les ordres et un suivi, et envoie la liste des missions (identifiants et noms de fichiers, jamais un chemin) ; case decochee, il vide et retire ce dossier.
Version 1.12.0 : la meme case permet de regler la pause automatique (ordre pause-auto, fichier commande\regle.txt, cle pause_auto de l'etat), et un ordre de
mission recu a la fin d'un passage n'est plus refuse.
Version 1.13.0 : la meme case permet de deposer une mission et d'en supprimer une (ordres mission-deposer et mission-supprimer) : tout cela est dans
readyroom_depot.ps1, charge avec le pilotage. Il telecharge alors le fichier depose depuis la Ready Room (un GET, le meme jeton, la meme adresse, aucune
redirection suivie) dans le dossier Missions de l'instance, et range a Missions\ReadyRoom-corbeille les fichiers remplaces ou supprimes, 30 jours.
Version 1.14.0 : la case " Arreter la machine depuis la Ready Room " (cle arret_machine, eteinte par defaut, avec pilotage_serveur) permet d'eteindre la
machine (ordres machine-arreter et machine-annuler) : tout cela est dans readyroom_arret.ps1. L'ordre en cours est note dans readyroom_envoi.arret, a cote du
script ; pendant l'arret, ni passe, ni calque, ni mise a jour.

Usage : powershell.exe -NoProfile -ExecutionPolicy Bypass -File readyroom_envoi.ps1 [-Config <chemin>] [-Mode periodique|extinction]
Codes de sortie : 0 passe faite (meme si des envois ont echoue, ou si une autre passe tient le verrou) ; 2 configuration refusee ;
1 verrou ou journal impossibles (droits, chemin : message sur la sortie d'erreur, rien n'est envoye) ou erreur interne inattendue.
Fonctionne sous Windows PowerShell 5.1 et sous PowerShell 7, sans module. Ce fichier est en ASCII pur (PowerShell 5.1 lit
un fichier sans BOM dans la page de code du systeme).
#>
[CmdletBinding()]
param(
    [string]$Config,
    [ValidateSet('periodique', 'extinction')]
    [string]$Mode = 'periodique'
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$script:Debut = [System.Diagnostics.Stopwatch]::StartNew()
$script:Mode = $Mode
$script:Jeton = ''
$script:CodeSortie = 1
$script:DerniereErreur = ''
$script:JournalEnPanne = $false
$script:Envoyes = 0
$script:MajDispo = $false
$script:MajErreurChargement = ''
$script:CalqueDispo = $false
$script:CalqueErreurChargement = ''
$script:OrdresDispo = $false
$script:OrdresErreurChargement = ''
$script:EtatDispo = $false
$script:PilDispo = $false               # le pilotage des missions (1.11.0), charge aussi case decochee, pour conclure un dossier garde
$script:ArretDispo = $false             # l'arret de la machine (1.14.0), charge case cochee ou quand un ordre d'arret est note
$script:DernierePasse = $null           # les compteurs de la derniere passe (Invoke-Passe) : le detail de l'ordre rrlog
$script:BorneCanalS = $null             # posee par l'ordre rrlog du canal (et seulement par lui) : aucun envoi de .rrlog ne commence au-dela, en s depuis $script:Debut
$script:BorneCanalReseauS = $null       # idem : le delai d'un envoi est ramene au temps restant jusqu'a cet instant (au plus 60 s)
$script:BorneCanalJouee = $false        # la borne ci-dessus a arrete un envoi
$script:VersionDebutPasse = ''          # la version de maj.json au debut du passage (lue seulement quand le canal peut s'ouvrir)
$script:DossierScript = $PSScriptRoot
if ([string]::IsNullOrEmpty($script:DossierScript)) { $script:DossierScript = Split-Path -Parent $MyInvocation.MyCommand.Path }
if ([string]::IsNullOrEmpty($Config)) { $Config = Join-Path $script:DossierScript 'readyroom_envoi.json' }
$script:Journal = Join-Path $script:DossierScript 'readyroom_envoi.log'
$script:TailleJournalMax = 1048576      # 1 Mo (1 048 576 octets) : au-dela, le journal devient readyroom_envoi.log.1
$script:Utf8 = New-Object System.Text.UTF8Encoding($false)
$script:Signal = Join-Path $script:DossierScript 'readyroom_envoi.ceder'   # le signal de cession (version 1.9.0) : pose par qui attend le verrou, lu par le canal d'ordres
$script:SignalSuivi = $true             # faux si un signal oublie n'a pas pu etre efface : ce passage ne le suit pas
$script:CessionS = 15                   # l'attente du verrou a l'extinction, au plus

if ($PSVersionTable.PSVersion.Major -le 5) {
    # Windows PowerShell 5.1 : TLS 1.2 force (le defaut de .NET Framework est plus ancien)
    [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12
}
Add-Type -AssemblyName System.Net.Http

# ------------------------------------------------------------------ configuration (meme texte dans installer_envoi.ps1)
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

# ------------------------------------------------------------------ les dossiers releves (version 1.1.0)
function Get-RacineSavedGames {
    param($Cfg)
    # la racine Saved Games : la cle saved_games de la configuration, sinon le parent de <instance>\Logs\ReadyRoom deduit de "dossier" ;
    # '' si "dossier" n'a pas cette forme
    if ($Cfg.SavedGames.Length -gt 0) { return $Cfg.SavedGames }
    $d = $Cfg.Dossier.TrimEnd('\', '/')
    $m = [regex]::Match($d, '^(?<racine>.+)[\\/][^\\/]+[\\/]Logs[\\/]ReadyRoom$', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    if ($m.Success) { return $m.Groups['racine'].Value }
    return ''
}

function Get-NomInstance {
    param([string]$Dossier)
    # <instance> dans <...>\<instance>\Logs\ReadyRoom ; a defaut le nom du dossier lui-meme
    $d = $Dossier.TrimEnd('\', '/')
    $m = [regex]::Match($d, '[\\/]([^\\/]+)[\\/]Logs[\\/]ReadyRoom$', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    if ($m.Success) { return $m.Groups[1].Value }
    $i = $d.LastIndexOfAny([char[]]@('\', '/'))
    if ($i -ge 0) { return $d.Substring($i + 1) }
    return $d
}

function Test-LienOuJonction {
    param([string]$Chemin)
    try {
        $di = New-Object System.IO.DirectoryInfo($Chemin)
        return (($di.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)
    }
    catch { return $true }
}

function Get-DossiersReleves {
    param($Cfg)
    # Rend la liste des dossiers a relever : { Dossier ; Instance }. "dossier" d'abord, puis le Logs\ReadyRoom de chaque
    # sous-dossier direct de la racine (par ordre alphabetique, 32 au plus), sans suivre ni lien ni jonction.
    $res = New-Object System.Collections.ArrayList
    $null = $res.Add([pscustomobject]@{ Dossier = $Cfg.Dossier; Instance = (Get-NomInstance -Dossier $Cfg.Dossier) })
    $racine = Get-RacineSavedGames -Cfg $Cfg
    if ($racine.Length -eq 0) {
        Write-Journal '-' 'dossier hors de la forme <instance>\Logs\ReadyRoom : ce dossier seul est releve'
        return $res
    }
    $noms = New-Object System.Collections.ArrayList
    try {
        $rd = New-Object System.IO.DirectoryInfo($racine)
        foreach ($sd in $rd.GetDirectories()) {
            if (($sd.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
            $logs = [System.IO.Path]::Combine($sd.FullName, 'Logs')
            $rr = [System.IO.Path]::Combine($logs, 'ReadyRoom')
            if ((Test-LienOuJonction -Chemin $logs) -or (Test-LienOuJonction -Chemin $rr)) { continue }
            if ([System.IO.Directory]::Exists($rr)) { $null = $noms.Add($sd.Name) }
        }
    }
    catch {
        Write-Journal '-' ('racine Saved Games illisible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ' ; le dossier de la configuration seul est releve')
        return $res
    }
    $tries = @($noms | Sort-Object { $_.ToLowerInvariant() }, { $_ })
    if ($tries.Count -gt 32) {
        Write-Journal '-' ('plus de 32 instances : les 32 premieres par ordre alphabetique sont relevees (' + $tries.Count + ' trouvees)')
        $tries = @($tries[0..31])
    }
    foreach ($nom in $tries) {
        $dossier = [System.IO.Path]::Combine($racine, $nom, 'Logs', 'ReadyRoom')
        $deja = $false
        foreach ($x in $res) {
            if ([string]::Equals($x.Dossier.TrimEnd('\', '/'), $dossier.TrimEnd('\', '/'), [System.StringComparison]::OrdinalIgnoreCase)) { $deja = $true }
        }
        if (-not $deja) { $null = $res.Add([pscustomobject]@{ Dossier = $dossier; Instance = $nom }) }
    }
    return $res
}

# ------------------------------------------------------------------ journal
function Get-DateIso {
    return [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
}

function Write-Journal {
    param([string]$Fichier, [string]$Texte)
    # une ligne par fait : date UTC, mode, fichier, resultat. Le jeton n'y figure jamais.
    $ligne = (Get-DateIso) + "`t" + $script:Mode + "`t" + $Fichier + "`t" + $Texte
    if ($script:Jeton.Length -gt 0) { $ligne = $ligne.Replace($script:Jeton, '***') }
    $ligne = $ligne -replace "[\r\n]+", ' '
    try {
        $fi = New-Object System.IO.FileInfo($script:Journal)
        if ($fi.Exists -and ($fi.Length -gt $script:TailleJournalMax)) {
            try {
                [System.IO.File]::Delete($script:Journal + '.1')
                [System.IO.File]::Move($script:Journal, $script:Journal + '.1')
            }
            catch { }
        }
        $fs = New-Object System.IO.FileStream($script:Journal, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
        try {
            $octets = $script:Utf8.GetBytes($ligne + "`n")
            $fs.Write($octets, 0, $octets.Length)
        }
        finally { $fs.Dispose() }
    }
    catch {
        if (-not $script:JournalEnPanne) {
            $script:JournalEnPanne = $true
            [Console]::Error.WriteLine('readyroom_envoi : le journal ne s ecrit pas (' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ')')
        }
    }
    Write-Host $ligne
}

function Get-ErreurInterne {
    param($Ex)
    # New-Object enveloppe l'erreur du constructeur dans une MethodInvocationException : on lit la plus interne
    $e = $Ex
    while ($null -ne $e.InnerException) { $e = $e.InnerException }
    return $e
}

function Test-Journal {
    # vrai si le journal peut etre ouvert en ajout ; sinon un message sur la sortie d'erreur et faux
    $fs = $null
    try {
        $fs = New-Object System.IO.FileStream($script:Journal, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
        return $true
    }
    catch {
        [Console]::Error.WriteLine('readyroom_envoi : le journal est impossible (' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ') : rien n est envoye')
        return $false
    }
    finally { if ($null -ne $fs) { $fs.Dispose() } }
}

function Test-ViolationPartage {
    param($Ex)
    # une violation de partage (Windows 32 ou 33 ; flock refuse sous Linux : 11) et rien d'autre
    $Ex = Get-ErreurInterne -Ex $Ex
    if ($Ex -isnot [System.IO.IOException]) { return $false }
    $c = $Ex.HResult -band 0xFFFF
    return (($c -eq 32) -or ($c -eq 33) -or ($c -eq 11))
}

# ------------------------------------------------------------------ petits outils
function Open-Verrou {
    return (New-Object System.IO.FileStream((Join-Path $script:DossierScript 'readyroom_envoi.verrou'), [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None))
}

function Set-Signal {
    # la passe qui tient le verrou attend peut-etre dans le canal : ce fichier le lui demande
    try { if (-not [System.IO.File]::Exists($script:Signal)) { [System.IO.File]::WriteAllText($script:Signal, '') } }
    catch { }
}

function Clear-Signal {
    # la main est obtenue : le signal (le sien, ou un signal oublie) n'a plus d'objet. S'il ne s'efface pas, une ligne et ce passage ne le suit pas.
    try { [System.IO.File]::Delete($script:Signal) }
    catch {
        $script:SignalSuivi = $false
        Write-Journal '-' ('signal de cession non efface : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name)
    }
}

function Request-Verrou {
    param($Cfg)
    # le verrou, ou $null s'il reste tenu. A l'extinction (version 1.9.0), la passe qui le tient attend peut-etre dans le canal : signal de cession, puis un
    # nouvel essai toutes les 500 ms, 15 s au plus et jamais au-dela de borne_extinction_s. Le signal est repose a chaque essai : un passage periodique qui
    # vient de prendre le verrou l'efface. Une autre erreur que le partage remonte a l'appelant.
    $fin = [Math]::Min($script:Debut.Elapsed.TotalSeconds + $script:CessionS, [double]$Cfg.BorneS)
    while ($true) {
        try { return (Open-Verrou) }
        catch { if (-not (Test-ViolationPartage -Ex $_.Exception)) { throw } }
        if (($script:Mode -ne 'extinction') -or ($script:Debut.Elapsed.TotalSeconds -ge $fin)) { return $null }
        Set-Signal
        [System.Threading.Thread]::Sleep(500)
    }
}

function ConvertTo-NomEncode {
    param([string]$Nom)
    # encodage en pourcent de l'UTF-8 : tout octet hors A-Z a-z 0-9 - _ . ~ est encode
    $sb = New-Object System.Text.StringBuilder
    foreach ($o in $script:Utf8.GetBytes($Nom)) {
        if ((($o -ge 48) -and ($o -le 57)) -or (($o -ge 65) -and ($o -le 90)) -or (($o -ge 97) -and ($o -le 122)) -or ($o -eq 45) -or ($o -eq 95) -or ($o -eq 46) -or ($o -eq 126)) {
            $null = $sb.Append([char]$o)
        }
        else {
            $null = $sb.Append('%').Append($o.ToString('X2'))
        }
    }
    return $sb.ToString()
}

function Get-Sha256Hex {
    param([byte[]]$Octets)
    $h = [System.Security.Cryptography.SHA256]::Create()
    try { $brut = $h.ComputeHash($Octets) }
    finally { $h.Dispose() }
    return ([System.BitConverter]::ToString($brut) -replace '-', '').ToLowerInvariant()
}

function ConvertTo-Gzip {
    param([byte[]]$Octets)
    $ms = New-Object System.IO.MemoryStream
    $gz = New-Object System.IO.Compression.GZipStream($ms, [System.IO.Compression.CompressionMode]::Compress, $true)
    try { $gz.Write($Octets, 0, $Octets.Length) }
    finally { $gz.Dispose() }
    $res = $ms.ToArray()
    $ms.Dispose()
    return , $res
}

function Read-Fichier {
    param([string]$Chemin)
    # lecture entiere, en partageant lecture et ecriture (File.ReadAllBytes refuserait un fichier encore ouvert en ecriture)
    $fs = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
        $ms = New-Object System.IO.MemoryStream
        $fs.CopyTo($ms)
        $res = $ms.ToArray()
        $ms.Dispose()
    }
    finally { $fs.Dispose() }
    return , $res
}

function Get-DerniereLigne {
    param([string]$Chemin)
    # derniere ligne non vide (lue dans les 16 derniers Ko) ; $null si le fichier ne se lit pas
    $fs = $null
    try {
        $fs = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        $n = [int][Math]::Min($fs.Length, 16384)
        if ($n -eq 0) { return '' }
        $null = $fs.Seek(-$n, [System.IO.SeekOrigin]::End)
        $tampon = New-Object byte[] $n
        $lu = 0
        while ($lu -lt $n) {
            $k = $fs.Read($tampon, $lu, $n - $lu)
            if ($k -le 0) { break }
            $lu += $k
        }
        $lignes = $script:Utf8.GetString($tampon, 0, $lu).Split("`n")
        for ($i = $lignes.Length - 1; $i -ge 0; $i--) {
            $l = $lignes[$i].TrimEnd("`r")
            if ($l.Trim().Length -gt 0) { return $l }
        }
        return ''
    }
    catch { return $null }
    finally { if ($null -ne $fs) { $fs.Dispose() } }
}

function Test-PartageSansEcriture {
    param([string]$Chemin)
    # vrai si le fichier s'ouvre en lecture en refusant l'ecriture aux autres : personne ne l'ecrit
    $fs = $null
    try {
        $fs = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
        return $true
    }
    catch { return $false }
    finally { if ($null -ne $fs) { $fs.Dispose() } }
}

function Test-FichierFini {
    param([System.IO.FileInfo]$Fi, $Cfg)
    # Fini : derniere ligne F ; ou plus ecrit depuis stable_min minutes ET ouvrable avec un partage qui refuse l'ecriture
    # (sur NTFS la date lue ne bouge pas tant que le hook tient son handle : l'age seul ne prouve rien) ; ou, en mode
    # extinction, ouvrable ainsi (sans condition d'age).
    $Fi.Refresh()
    $der = Get-DerniereLigne -Chemin $Fi.FullName
    if (($null -ne $der) -and $der.StartsWith("F`t", [System.StringComparison]::Ordinal)) { return $true }
    $assezVieux = (([DateTime]::UtcNow - $Fi.LastWriteTimeUtc).TotalMinutes -gt $Cfg.StableMin)
    if ($assezVieux -or ($script:Mode -eq 'extinction')) { return (Test-PartageSansEcriture -Chemin $Fi.FullName) }
    return $false
}

function Test-Marqueur {
    param([string]$Chemin)
    foreach ($m in '.envoye', '.sansjoueur', '.refuse') {
        if ([System.IO.File]::Exists($Chemin + $m)) { return $true }
    }
    return $false
}

function Write-Marqueur {
    param([string]$Chemin, [string]$Suffixe, [string]$Code, [string]$Sha)
    $ligne = (Get-DateIso) + ' ' + $Code
    if ($Sha.Length -gt 0) { $ligne += ' ' + $Sha }
    [System.IO.File]::WriteAllText($Chemin + $Suffixe, $ligne + "`n", $script:Utf8)
}

function Test-BorneAtteinte {
    param($Cfg)
    # la borne du canal (1.7.0) : posee par l'ordre rrlog, seulement le temps de cet ordre ; hors canal elle est $null et rien ne change
    if (($null -ne $script:BorneCanalS) -and ($script:Debut.Elapsed.TotalSeconds -ge $script:BorneCanalS)) { $script:BorneCanalJouee = $true; return $true }
    return (($script:Mode -eq 'extinction') -and ($script:Debut.Elapsed.TotalSeconds -ge $Cfg.BorneS))
}

# ------------------------------------------------------------------ la purge
function Invoke-Purge {
    param($Cfg, [string]$Dossier, [string]$Instance)
    # un marqueur plus vieux que purge_jours : le .rrlog correspondant et le marqueur sont supprimes. Rien d'autre.
    $limite = [DateTime]::UtcNow.AddDays(-$Cfg.PurgeJours)
    $di = New-Object System.IO.DirectoryInfo($Dossier)
    foreach ($mk in $di.GetFiles('*.rrlog.*')) {
        if ($mk.Name -notmatch '(?i)\.rrlog\.(envoye|sansjoueur|refuse)$') { continue }
        $mk.Refresh()
        if ($mk.LastWriteTimeUtc -ge $limite) { continue }
        $nomRr = $mk.Name -replace '(?i)\.(envoye|sansjoueur|refuse)$', ''
        $rr = [System.IO.Path]::Combine($Dossier, $nomRr)
        $etiq = $Instance + '\' + $nomRr
        try {
            if ([System.IO.File]::Exists($rr)) { [System.IO.File]::Delete($rr) }
            [System.IO.File]::Delete($mk.FullName)
            Write-Journal $etiq 'purge'
        }
        catch { Write-Journal $etiq ('purge impossible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
    }
}

# ------------------------------------------------------------------ l'envoi : un POST, le code de reponse seul compte
function New-ClientHttp {
    $h = New-Object System.Net.Http.HttpClientHandler
    $h.AllowAutoRedirect = $false          # une redirection n'est pas une reponse du contrat : panne passagere
    $c = New-Object System.Net.Http.HttpClient($h)
    $delai = 60
    if ($null -ne $script:BorneCanalReseauS) {
        # sous l'ordre rrlog du canal : le delai d'un envoi est ramene au temps restant jusqu'a la borne du reseau (au moins 1 s)
        $delai = [Math]::Max(1.0, [Math]::Min(60.0, $script:BorneCanalReseauS - $script:Debut.Elapsed.TotalSeconds))
    }
    $c.Timeout = [TimeSpan]::FromSeconds($delai)
    return , $c
}

function Send-Rrlog {
    param($Client, $Cfg, [string]$Nom, [string]$Sha, [byte[]]$Gz)
    # rend le code HTTP, ou 0 si aucune reponse (connexion refusee, coupee, delai de 60 s...)
    $req = $null
    try {
        $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Post, $Cfg.Adresse)
        $null = $req.Headers.TryAddWithoutValidation('Authorization', 'Bearer ' + $Cfg.Jeton)
        $null = $req.Headers.TryAddWithoutValidation('X-RR-Fichier', (ConvertTo-NomEncode -Nom $Nom))
        $null = $req.Headers.TryAddWithoutValidation('X-RR-Sha256', $Sha)
        $contenu = [System.Net.Http.ByteArrayContent]::new([byte[]]$Gz)
        $contenu.Headers.ContentType = New-Object System.Net.Http.Headers.MediaTypeHeaderValue('application/gzip')
        $req.Content = $contenu
        $req.Headers.ExpectContinue = $true       # un 401 ou un 413 arrive avant le corps
        $rep = $Client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
        try { return [int]$rep.StatusCode }
        finally { $rep.Dispose() }
    }
    catch {
        $e = $_.Exception
        while ($null -ne $e.InnerException) { $e = $e.InnerException }
        $msg = [string]$e.Message
        if ($msg.Length -gt 200) { $msg = $msg.Substring(0, 200) }
        $script:DerniereErreur = $e.GetType().Name + ' : ' + $msg
        return 0
    }
    finally { if ($null -ne $req) { $req.Dispose() } }
}

# ------------------------------------------------------------------ une passe
function Invoke-Passe {
    param($Cfg)
    $n = @{ envoye = 0; sansjoueur = 0; refuse = 0; echec = 0; attente = 0 }
    Write-Journal '-' 'passe : debut'
    $dossiers = @(Get-DossiersReleves -Cfg $Cfg)

    # chaque dossier est traite comme l'etait le dossier unique : purge, liste ; un dossier illisible n'arrete pas la passe
    $liste = New-Object System.Collections.ArrayList
    foreach ($dos in $dossiers) {
        try {
            Invoke-Purge -Cfg $Cfg -Dossier $dos.Dossier -Instance $dos.Instance
            $di = New-Object System.IO.DirectoryInfo($dos.Dossier)
            foreach ($f in $di.GetFiles('*.rrlog')) {
                if ($f.Name.EndsWith('.rrlog', [System.StringComparison]::OrdinalIgnoreCase) -and (-not (Test-Marqueur -Chemin $f.FullName))) {
                    $f.Refresh()
                    $null = $liste.Add([pscustomobject]@{ Fi = $f; Instance = $dos.Instance; LastWriteTimeUtc = $f.LastWriteTimeUtc; Name = $f.Name })
                }
            }
        }
        catch { Write-Journal ($dos.Instance + '\') ('dossier illisible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ', passe au suivant') }
    }
    $fichiers = @($liste | Sort-Object -Property LastWriteTimeUtc, Name)

    $client = $null
    try {
        foreach ($it in $fichiers) {
            $fi = $it.Fi
            if (Test-BorneAtteinte -Cfg $Cfg) { Write-Journal '-' 'borne atteinte : plus aucun envoi ne commence'; break }
            $nom = $it.Instance + '\' + $fi.Name
            try {
                if (-not (Test-FichierFini -Fi $fi -Cfg $Cfg)) {
                    $n.attente++
                    Write-Journal $nom 'en cours : laisse pour une passe suivante'
                    continue
                }
                $octets = Read-Fichier -Chemin $fi.FullName
                $texte = $script:Utf8.GetString($octets)
                if (-not [regex]::IsMatch($texte, '(?m)^J\t[^\t\r\n]*\t[^\t\r\n]*\t(?:connexion|reprise)(?:\t|\r|$)')) {
                    Write-Marqueur -Chemin $fi.FullName -Suffixe '.sansjoueur' -Code '-' -Sha ''
                    $n.sansjoueur++
                    Write-Journal $nom 'sans joueur : ne part pas'
                    continue
                }
                $texte = $null
                if (Test-BorneAtteinte -Cfg $Cfg) { Write-Journal '-' 'borne atteinte : plus aucun envoi ne commence'; break }
                $sha = Get-Sha256Hex -Octets $octets
                $gz = ConvertTo-Gzip -Octets $octets
                if (($null -eq $client) -or ($null -ne $script:BorneCanalReseauS)) {
                    if ($null -ne $client) { $client.Dispose() }
                    $client = New-ClientHttp          # sous la borne du canal : un client par envoi, au delai du temps restant
                }
                $code = Send-Rrlog -Client $client -Cfg $Cfg -Nom $fi.Name -Sha $sha -Gz $gz
                if (($code -eq 201) -or ($code -eq 200)) {
                    Write-Marqueur -Chemin $fi.FullName -Suffixe '.envoye' -Code ([string]$code) -Sha $sha
                    $n.envoye++
                    if ($code -eq 201) { Write-Journal $nom 'envoye 201' } else { Write-Journal $nom 'envoye 200 (deja recu)' }
                }
                elseif (($code -eq 413) -or ($code -eq 422)) {
                    Write-Marqueur -Chemin $fi.FullName -Suffixe '.refuse' -Code ([string]$code) -Sha ''
                    $n.refuse++
                    Write-Journal $nom ('refuse ' + $code + ' : ne repart plus')
                }
                elseif ($code -eq 401) {
                    Write-Journal $nom 'jeton refuse 401 : la passe s arrete'
                    break
                }
                else {
                    $n.echec++
                    if ($code -eq 0) { Write-Journal $nom ('echec : aucune reponse (' + $script:DerniereErreur + '), repartira a la passe suivante') }
                    else { Write-Journal $nom ('echec : reponse ' + $code + ', repartira a la passe suivante') }
                }
            }
            catch {
                $n.echec++
                Write-Journal $nom ('erreur : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ', repartira a la passe suivante')
            }
        }
    }
    finally { if ($null -ne $client) { $client.Dispose() } }
    $script:Envoyes = $n.envoye
    $script:DernierePasse = $n
    Write-Journal '-' ('passe : fin, envoyes ' + $n.envoye + ', sans joueur ' + $n.sansjoueur + ', refuses ' + $n.refuse + ', echecs ' + $n.echec + ', en cours ' + $n.attente)
}

function Invoke-EtapeMaj {
    param($Cfg)
    # la mise a jour de l'agent, apres la passe : jamais une erreur ici n'arrete l'envoi
    try {
        $paquet = Split-Path -Parent $script:DossierScript
        $maj = [System.IO.Path]::Combine($paquet, 'maj.json')
        if (-not [System.IO.File]::Exists($maj)) { return }
        if (-not $script:MajDispo) {
            Write-Journal 'maj' ('mise a jour indisponible : readyroom_maj.ps1 ne se charge pas (' + $script:MajErreurChargement + ')')
            return
        }
        $c = [pscustomobject]@{
            Adresse = $Cfg.Adresse; Jeton = $Cfg.Jeton; Dossier = $Cfg.Dossier; MajMode = $Cfg.MajMode; MajPilotage = $Cfg.MajPilotage
            RacineSavedGames = (Get-RacineSavedGames -Cfg $Cfg)
        }
        Invoke-MajSurPasse -Cfg $c -Paquet $paquet -ApresEnvoi ($script:Envoyes -gt 0)
    }
    catch { Write-Journal 'maj' ('erreur : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ', rien n est change') }
}

function Invoke-EtapeCalque {
    param($Cfg)
    # le calque Battleground, apres les .rrlog et avant la mise a jour : jamais une erreur ici ne change le code de sortie, les marqueurs ni la mise a jour.
    # Calque eteint (le defaut) : rien, pas une ligne au journal.
    try {
        if (-not $Cfg.BgActif) { return }
        # le calque Battleground (version 1.4.0) : son code est a cote, dans readyroom_calque.ps1 ; il ne se charge qu'ici (apres les .rrlog, mode periodique, calque
        # actif) : eteint, ou a l'extinction, le script fait exactement ce qu'il faisait avant ; s'il ne se charge pas, l'envoi continue sans lui
        try {
            . (Join-Path $script:DossierScript 'readyroom_calque.ps1')
            $script:CalqueJournal = { param($t) Write-Journal 'calque' $t }
            $script:CalqueDispo = $true
        }
        catch { $script:CalqueErreurChargement = (Get-ErreurInterne -Ex $_.Exception).GetType().Name }
        if (-not $script:CalqueDispo) {
            Write-Journal 'calque' ('calque indisponible : readyroom_calque.ps1 ne se charge pas (' + $script:CalqueErreurChargement + ')')
            return
        }
        Invoke-Calque -Cfg $Cfg -Paquet (Split-Path -Parent $script:DossierScript) -DossierEtat (Join-Path $script:DossierScript 'calque')
    }
    catch { Write-Journal 'calque' ('erreur : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ', rien n est envoye') }
}

function Get-VersionManifeste {
    # la version de maj.json (RRA-Vx.y.z) du paquet, ou '' si le fichier manque ou ne se lit pas
    try {
        $f = Join-Path (Split-Path -Parent $script:DossierScript) 'maj.json'
        if (-not [System.IO.File]::Exists($f)) { return '' }
        $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($f, $script:Utf8))
        if (($null -eq $o) -or ($o -isnot [System.Management.Automation.PSCustomObject])) { return '' }
        $p = $o.PSObject.Properties['version']
        if (($null -ne $p) -and ($p.Value -is [string]) -and ([regex]::IsMatch([string]$p.Value, '\ARRA-V[0-9]+\.[0-9]+\.[0-9]+\z'))) { return [string]$p.Value }
    }
    catch { }
    return ''
}

function Remove-EtatDossiers {
    param($Cfg)
    # la cle etat est coupee : le dossier etat de chaque instance est retire s'il existe ; sinon rien, pas une ligne
    if (-not $script:MajDispo) { return }
    try {
        foreach ($i in @(Get-InstancesAvecAgent -Racine (Get-RacineSavedGames -Cfg $Cfg) -DossierEnregistrements $Cfg.Dossier)) {
            try { Remove-EtatDossier -Instance $i.Chemin }
            catch { Write-Journal 'etat' ('dossier etat non retire : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
        }
    }
    catch { Write-Journal 'etat' ('erreur : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
}

function Initialize-Pilotage {
    param($Cfg)
    # le pilotage des missions (version 1.11.0) : son code est a cote, dans readyroom_pilotage.ps1 ; il ne se charge que case cochee, ou quand un dossier
    # commande d'une case decochee reste a retirer. Case decochee sans dossier : rien, pas une ligne. Rend le bloc qui le charge, ou $null.
    if (-not $script:MajDispo) { return $null }
    if (-not $Cfg.PilotageServeur) {
        try {
            $reste = $false
            foreach ($i in @(Get-InstancesAvecAgent -Racine (Get-RacineSavedGames -Cfg $Cfg) -DossierEnregistrements $Cfg.Dossier)) {
                if ([System.IO.Directory]::Exists([System.IO.Path]::Combine($i.Chemin, 'Logs', 'ReadyRoom', 'commande'))) { $reste = $true }
            }
            if (-not $reste) { return $null }
        }
        catch { return $null }
    }
    return (Join-Path $script:DossierScript 'readyroom_pilotage.ps1')
}

function Invoke-EtapeOrdres {
    param($Cfg)
    # le canal d'ordres, apres la mise a jour : jamais une erreur ici ne change le code de sortie, les marqueurs ni la mise a jour.
    # Cle ordres coupee ("ordres": false ou hors forme) ou mode extinction : rien, pas une ligne au journal, et le module n'est meme pas ouvert.
    try {
        if ((-not $Cfg.Ordres) -and ($script:Mode -eq 'periodique')) {
            # canal coupe : les ordres gardes pour un passage suivant (1.11.0) sont effaces sans etre joues
            try { [System.IO.File]::Delete((Join-Path $script:DossierScript 'readyroom_envoi.ordres')) } catch { }
        }
        if ((-not $Cfg.Ordres) -or ($script:Mode -ne 'periodique')) { return }
        # une mise a jour installee dans ce passage : le canal ne s'ouvre pas (le module du disque serait neuf, le script d'envoi en memoire l'ancien)
        if (($script:VersionDebutPasse.Length -gt 0) -and ((Get-VersionManifeste) -cne $script:VersionDebutPasse)) {
            Write-Journal 'ordres' 'canal non ouvert : mise a jour installee dans ce passage'
            return
        }
        # le canal (version 1.7.0) : son code est a cote, dans readyroom_ordres.ps1 ; il ne se charge qu'ici (mode periodique, cle ordres non coupee) : coupee, ou a l'extinction,
        # le script fait exactement ce qu'il faisait avant ; s'il ne se charge pas, le passage finit sans lui
        try {
            . (Join-Path $script:DossierScript 'readyroom_ordres.ps1')
            $script:OrdresJournal = { param($t) Write-Journal 'ordres' $t }
            if ($script:SignalSuivi) { $script:OrdresSignal = $script:Signal }
            $script:OrdresConfig = $Config          # le rapport de diagnostic (1.10.0) lit la configuration et le journal de ce passage
            $script:OrdresJournalChemin = $script:Journal
            $script:OrdresDispo = $true
        }
        catch { $script:OrdresErreurChargement = (Get-ErreurInterne -Ex $_.Exception).GetType().Name }
        if (-not $script:OrdresDispo) {
            Write-Journal 'ordres' ('canal indisponible : readyroom_ordres.ps1 ne se charge pas (' + $script:OrdresErreurChargement + ')')
            return
        }
        if ($script:EtatDispo) { $script:OrdresAvantGet = { Invoke-EtatCanal } }
        if ($script:PilDispo) {
            $script:OrdresMission = { param($x, $id, $type, $recu) Invoke-PilOrdre -X $x -Id $id -Type $type -RecuS $recu }
            $script:OrdresMissionConnu = { param($id) Test-PilConnu -Id $id }
            $script:OrdresACote = { Invoke-PilSuivi -Canal; if ($script:ArretDispo) { Invoke-ArretTour } }
        }
        if ($script:ArretDispo) { Set-ArretCrochets; Start-ArretRetenue }          # apres le chargement du canal, qui remet ses variables
        Invoke-Ordres -Cfg $Cfg -Paquet (Split-Path -Parent $script:DossierScript)
        # le preavis d'un arret de la machine fini : plus que la fermeture, ni liste ni etat
        if ($script:PilDispo -and (-not ($script:ArretDispo -and $script:ArretPret))) { Invoke-PilSuivi -Fin }
        if ($script:EtatDispo) { Write-EtatBilan }
    }
    catch { Write-Journal 'ordres' ('erreur : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ', le canal se ferme') }
}

function Invoke-Envoi {
    try { $cfg = Get-ConfigurationEnvoi -Chemin $Config }
    catch {
        Write-Journal '-' $_.Exception.Message
        $script:CodeSortie = 2
        return
    }
    $script:Jeton = $cfg.Jeton
    $verrou = $null
    try { $verrou = Request-Verrou -Cfg $cfg }
    catch {
        [Console]::Error.WriteLine('readyroom_envoi : le verrou est impossible (' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ') : rien n est envoye')
        $script:CodeSortie = 1
        return
    }
    if ($null -eq $verrou) {
        Write-Journal '-' 'une autre passe est en cours : rien a faire'
        $script:CodeSortie = 0
        return
    }
    try {
        if (-not (Test-Journal)) {
            $script:CodeSortie = 1
            return
        }
        # l'arret de la machine (1.14.0) : un ordre note est d'abord verifie, tous modes, avant tout le reste ; il ne passe jamais un demarrage de Windows
        $arret = ''
        $note = [System.IO.File]::Exists((Join-Path $script:DossierScript 'readyroom_envoi.arret'))
        if ($note -or ($cfg.ArretMachine -and ($script:Mode -eq 'periodique'))) {
            try {
                . (Join-Path $script:DossierScript 'readyroom_arret.ps1')
                $script:ArretDispo = $true
            }
            catch { Write-Journal 'machine' ('arret indisponible : readyroom_arret.ps1 ne se charge pas (' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ')') }
            if ($note -and $script:ArretDispo) { $arret = Invoke-ArretDepart -Cfg $cfg }
        }
        if ($arret -ceq 'demande') {
            # l'arret de Windows est demande : aucun appel a la Ready Room, d'aucune sorte
            Write-Journal 'machine' 'arret de Windows demande : aucun appel'
            $script:CodeSortie = 0
            return
        }
        Clear-Signal
        if ($cfg.Ordres -and ($script:Mode -eq 'periodique')) { $script:VersionDebutPasse = Get-VersionManifeste }
        if ($script:Mode -eq 'periodique') {
            $pilotage = Initialize-Pilotage -Cfg $cfg
            if ($cfg.Etat) {
                # l'etat du serveur (version 1.8.0) : son code est a cote, dans readyroom_etat.ps1 (qui charge le module du canal pour la requete) ; il ne se charge
                # qu'ici (mode periodique, cle etat non coupee) et part avant la passe ; s'il ne se charge pas, le passage continue sans lui
                try {
                    . (Join-Path $script:DossierScript 'readyroom_etat.ps1')
                    $script:EtatJournal = { param($t) Write-Journal 'etat' $t }
                    $script:EtatDispo = $true
                }
                catch { Write-Journal 'etat' ('etat indisponible : readyroom_etat.ps1 ne se charge pas (' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ')') }
            }
            else { Remove-EtatDossiers -Cfg $cfg }
            if ($null -ne $pilotage) {
                # charge apres l'etat (dont il se sert) et avant son premier envoi (qui porte pilotable)
                try {
                    . $pilotage
                    $script:PilJournal = { param($t) Write-Journal 'pilotage' $t }
                    $script:PilDispo = $true
                    if ($cfg.PilotageServeur) { Invoke-PilDepart -Cfg $cfg -Paquet (Split-Path -Parent $script:DossierScript) -Config $Config }
                    else { Invoke-PilExtinction -Cfg $cfg -Paquet (Split-Path -Parent $script:DossierScript) -Config $Config }
                }
                catch { Write-Journal 'pilotage' ('pilotage indisponible : readyroom_pilotage.ps1 ne se charge pas (' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ')') }
            }
            if ($script:ArretDispo) {
                Set-ArretContexte -Cfg $cfg -Paquet (Split-Path -Parent $script:DossierScript) -Config $Config
                if ($arret -ceq 'preavis') {
                    if ($script:PilDispo -and $cfg.Ordres) { Invoke-ArretReprise } else { Stop-Arret 'canal indisponible' }
                }
            }
            if ($cfg.Etat -and $script:EtatDispo) { Invoke-EtatDepart -Cfg $cfg -Paquet (Split-Path -Parent $script:DossierScript) }
            if ($script:PilDispo) { Invoke-PilSuivi }
        }
        # un passage qui n'est pas periodique (extinction) pendant le preavis : l'ordre tombe, et le passage envoie ses .rrlog comme d'habitude
        if (($script:Mode -ne 'periodique') -and ($arret -ceq 'preavis')) {
            Set-ArretContexte -Cfg $cfg -Paquet (Split-Path -Parent $script:DossierScript) -Config $Config
            Stop-Arret 'extinction pendant le preavis'
        }
        # pendant un arret de la machine, rien d'autre ne tourne : ni passe, ni calque, ni mise a jour (l'arret fait sa propre passe)
        $occupe = ($script:ArretDispo -and ($null -ne $script:Arret))
        if (-not $occupe) { Invoke-Passe -Cfg $cfg }
        if ($script:Mode -eq 'periodique') {
            if (-not $occupe) {
                Invoke-EtapeCalque -Cfg $cfg
                Invoke-EtapeMaj -Cfg $cfg
            }
            Invoke-EtapeOrdres -Cfg $cfg
            if ($script:ArretDispo) { Invoke-ArretSuite }
        }
        $script:CodeSortie = 0
    }
    finally {
        if ($script:PilDispo) { try { Stop-DepTransfert } catch { } }          # aucun telechargement ne survit au passage
        $verrou.Dispose()
    }
}

# la mise a jour (version 1.3.0) : son code est a cote, dans readyroom_maj.ps1 ; s'il ne se charge pas, l'envoi continue sans elle
try {
    . (Join-Path $script:DossierScript 'readyroom_maj.ps1')
    $script:MajJournal = { param($t) Write-Journal 'maj' $t }
    $script:MajDispo = $true
}
catch { $script:MajErreurChargement = (Get-ErreurInterne -Ex $_.Exception).GetType().Name }

try { Invoke-Envoi }
catch {
    $script:CodeSortie = 1
    Write-Journal '-' ('erreur interne : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name)
}
exit $script:CodeSortie
