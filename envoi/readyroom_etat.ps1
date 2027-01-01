<#
readyroom_etat.ps1 -- v1.14.0 -- 31 decembre 2026
L'etat du serveur : pour chaque instance DCS ou l'agent est installe, dire a la Ready Room si une mission tourne, est en pause, si DCS est arrete ou si on ne sait pas.
Il est charge par '.' (dot-source) par readyroom_envoi.ps1 (la tache planifiee), seulement au passage periodique, sauf si la cle "etat" de readyroom_envoi.json
le coupe (absente = true depuis la 1.9.0). Ce fichier ne s'execute pas seul.

Ce qu'il fait :
  - au depart du passage, avant l'envoi des .rrlog : il cree <instance>\Logs\ReadyRoom\etat (l'interrupteur du hook, jamais a travers un lien ou une jonction),
    lit l'etat de chaque instance et l'envoie (POST, adresse de la configuration dont le dernier segment rrlog devient etat, 10 s au plus) ;
  - pendant le canal d'ordres, avant chaque GET : il relit ; un etat different du dernier retenu part par un POST, un etat semblable est dit par
    l'en-tete X-RR-Agent-Etat: <id> du GET.
L'etat d'une instance vient de deux lectures : le verrou de Logs\dcs.log (tenu : DCS tourne) et la ligne que le hook ecrit dans Logs\ReadyRoom\etat\etat.txt.
Depuis la 1.11.0, chaque instance porte aussi la version de l'agent : celle qui tourne (etat\api.txt, ligne H du dernier .rrlog), celle qui est posee dans
l'instance (le noyau) et ce qui manque pour que la version posee serve. Trois numeros ou mots, jamais un chemin.
Depuis la 1.12.0, case " Piloter le serveur " cochee, chaque instance porte la regle de la pause automatique (cle " pause_auto "), absente tant que son hook ne
sait pas la jouer.
Depuis la 1.10.0, un etat inconnu porte sa cause (cle " cause ") : lue dans etat\erreur.txt (ecrit par le hook apres une erreur) et, a defaut, dans la ligne H du
dernier .rrlog (4 Kio).
Ce qui part : le nom du dossier de l'instance, le nom du serveur (serverSettings.lua), l'etat, depuis quand, le nom de la mission, le nombre de joueurs. Jamais un nom
de joueur, un UCID, une adresse, un mot de passe ni un chemin. Une panne ici est une ligne au journal et rien d'autre ; ni le jeton, ni un chemin, ni un nom de serveur
ou de mission n'y figurent.
La requete est celle du canal (Invoke-OrdresRequete) : ce fichier charge readyroom_ordres.ps1 et n'a pas de code reseau a lui ; charger n'ouvre aucun canal.

Windows PowerShell 5.1 et PowerShell 7, sans module. ASCII pur (5.1 lit un fichier sans BOM dans la page de code du systeme).
L'appelant fournit, pour le journal, $script:EtatJournal (un bloc qui recoit une ligne de texte), et les fonctions de readyroom_envoi.ps1 (Get-ErreurInterne,
Test-ViolationPartage, Test-LienOuJonction, Get-RacineSavedGames) et de readyroom_maj.ps1 (Get-InstancesAvecAgent, Test-EtatLien).
#>

# le canal n'est charge que s'il ne l'est pas : le recharger pendant un ordre (le diagnostic) remettrait ses variables a zero
if ($null -eq (Get-Command -Name 'Invoke-OrdresRequete' -CommandType Function -ErrorAction SilentlyContinue)) { . (Join-Path $PSScriptRoot 'readyroom_ordres.ps1') }

# ------------------------------------------------------------------ les constantes
$script:EtatDelaiPostS = 10               # le delai d'un POST d'etat
$script:EtatCorpsMax = 65536              # 64 Kio : le corps envoye
$script:EtatFraisS = 30                   # une ligne du hook de 30 s au plus fait foi sans regarder le verrou
$script:EtatVieuxS = 120                  # DCS tient dcs.log : une ligne de 120 s au plus vaut encore
$script:EtatFuturS = 60                   # une ligne ecrite a plus de 60 s dans le futur est ecartee
$script:EtatLigneMax = 4096               # les octets lus de etat.txt
$script:EtatRelectureMs = 100
$script:EtatCleMax = 64
$script:EtatTexteMax = 100                # le nom du serveur et celui de la mission
$script:EtatErreurFraisS = 180            # un erreur.txt du hook de 180 s au plus dit la cause
$script:EtatNoyauCause = New-Object System.Version(1, 10, 0)         # le premier noyau qui ecrit etat.txt la ou un write reussi ne rend rien (DCS) : avant, attend la prochaine mission
$script:EtatMargePoseS = 60              # " echec " : le noyau qui tourne a ete charge plus d'une minute apres la pose
$script:EtatVersionForme = '\A[0-9]{1,6}(\.[0-9]{1,6}){1,3}\z'
$script:EtatEtapes = @('dossier', 'pause', 'joueurs', 'mission', 'ouverture', 'ecriture', 'fermeture')

$script:EtatJournal = $null
$script:EtatCfg = $null
$script:EtatPaquet = ''
$script:EtatId = ''                       # le dernier id retenu, et l'etat envoye avec lui
$script:EtatSignature = ''
$script:EtatRefusee = ''                  # le dernier etat refuse (413, 422) : il ne repart pas
$script:EtatArret = $false                # 404, 401, 403 : plus d'etat dans ce passage
$script:EtatEnvois = 0                    # les envois retenus pendant le canal
$script:EtatDit = @{}                     # les causes deja au journal dans ce passage
$script:EtatNoms = @{}                    # le nom du serveur par instance, une fois par passage
$script:EtatNoyaux = @{}                  # la ligne H du dernier .rrlog par instance (version, instant), une fois par passage
$script:EtatCalque = $null                # le calque, charge a part (portee fille)

function Write-EtatLog {
    param([string]$Texte)
    if ($null -ne $script:EtatJournal) { & $script:EtatJournal $Texte }
}

function Write-EtatUneFois {
    param([string]$Cause, [string]$Texte)
    if ($script:EtatDit.ContainsKey($Cause)) { return }
    $script:EtatDit[$Cause] = $true
    Write-EtatLog $Texte
}

$script:EtatLigneLien = 'dossier etat non cree : lien ou jonction'
$script:EtatLigneAucune = 'aucune instance trouvee : etat non envoye'

# ------------------------------------------------------------------ l'interrupteur du hook
function Initialize-EtatDossier {
    param([string]$Instance)
    # <instance>\Logs\ReadyRoom\etat, avec ses parents s'ils manquent ; rien a travers un lien ou une jonction
    $p = $Instance
    if (Test-EtatLien -Chemin $p) { return }
    foreach ($s in 'Logs', 'ReadyRoom', 'etat') {
        $p = [System.IO.Path]::Combine($p, $s)
        if ([System.IO.Directory]::Exists($p)) { if (Test-LienOuJonction -Chemin $p) { Write-EtatUneFois 'lien' $script:EtatLigneLien; return } }
        else {
            if (Test-EtatLien -Chemin $p) { Write-EtatUneFois 'lien' $script:EtatLigneLien; return }          # un lien sans cible
            $null = [System.IO.Directory]::CreateDirectory($p)
        }
    }
}

# ------------------------------------------------------------------ les deux lectures
function Get-EtatVerrou {
    param([string]$Chemin)
    # le verrou de dcs.log : tenu (violation de partage : DCS l'ecrit), libre, absent ou illisible ; referme aussitot
    $fs = $null
    try {
        $fs = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
        return 'libre'
    }
    catch {
        $e = Get-ErreurInterne -Ex $_.Exception
        if (($e -is [System.IO.FileNotFoundException]) -or ($e -is [System.IO.DirectoryNotFoundException])) { return 'absent' }
        if (Test-ViolationPartage -Ex $e) { return 'tenu' }
        return 'illisible'
    }
    finally { if ($null -ne $fs) { $fs.Dispose() } }
}

function ConvertTo-EtatDate {
    param([string]$Texte)
    # une date UTC de la forme 2026-12-23T12:00:00Z ; $null sinon
    $d = [DateTime]::MinValue
    $style = [System.Globalization.DateTimeStyles]([System.Globalization.DateTimeStyles]::AssumeUniversal -bor [System.Globalization.DateTimeStyles]::AdjustToUniversal)
    if ([DateTime]::TryParseExact($Texte, "yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture, $style, [ref]$d)) { return $d }
    return $null
}

function Format-EtatDate {
    param([DateTime]$Date)
    return $Date.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
}

function ConvertFrom-EtatLigne {
    param([string]$Texte)
    # la ligne du hook : RRETAT, 1, instant, etat, depuis, joueurs, mission, fin ; $null si elle est hors forme ou incomplete
    $l = $Texte.TrimEnd([char[]]@("`r", "`n"))
    if ($l.IndexOf("`n") -ge 0) { return $null }
    $c = $l.Split([char]9)
    if (($c.Length -ne 8) -or ($c[0] -cne 'RRETAT') -or ($c[1] -cne '1') -or ($c[7] -cne 'fin')) { return $null }
    if (@('en-cours', 'en-pause', 'mission-arretee') -cnotcontains $c[3]) { return $null }
    $instant = ConvertTo-EtatDate -Texte $c[2]
    if (($null -eq $instant) -or ($null -eq (ConvertTo-EtatDate -Texte $c[4]))) { return $null }
    $joueurs = $null
    if ($c[5].Length -gt 0) {
        if ($c[5] -notmatch '\A[0-9]{1,6}\z') { return $null }
        $joueurs = [int]$c[5]
    }
    return [pscustomobject]@{ Etat = $c[3]; Instant = $instant; Depuis = $c[4]; Joueurs = $joueurs; Mission = $c[6] }
}

function Read-EtatFichier {
    param([string]$Chemin)
    # la ligne de etat.txt (partage lecture et ecriture, 4 Kio au plus) ; absent : $null ; hors forme : une relecture 100 ms plus tard, puis $null
    for ($essai = 0; $essai -lt 2; $essai++) {
        if ($essai -gt 0) { [System.Threading.Thread]::Sleep($script:EtatRelectureMs) }
        if (-not [System.IO.File]::Exists($Chemin)) { return $null }
        $fs = $null
        try {
            $fs = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
            $buf = New-Object byte[] $script:EtatLigneMax
            $lu = 0
            while ($lu -lt $buf.Length) {
                $n = $fs.Read($buf, $lu, $buf.Length - $lu)
                if ($n -le 0) { break }
                $lu += $n
            }
            $r = ConvertFrom-EtatLigne -Texte ((New-Object System.Text.UTF8Encoding($false)).GetString($buf, 0, $lu))
            if ($null -ne $r) { return $r }
        }
        catch { }
        finally { if ($null -ne $fs) { $fs.Dispose() } }
    }
    return $null
}

# ------------------------------------------------------------------ l'etat d'une instance (la table, premiere ligne qui s'applique)
function Get-EtatInstance {
    param($Ligne, [string]$Verrou, $DernierLog, [DateTime]$Maintenant)
    # $Ligne : la ligne du hook ou $null ; $DernierLog : la derniere ecriture de dcs.log ou $null ; rend { Etat ; Depuis ; Mission ; Joueurs }
    $f = $Ligne
    $age = 0.0
    if ($null -ne $f) {
        $age = ($Maintenant - $f.Instant).TotalSeconds
        if ($age -lt - $script:EtatFuturS) { $f = $null }
    }
    $tourne = (($null -ne $f) -and (($f.Etat -ceq 'en-cours') -or ($f.Etat -ceq 'en-pause')))
    if (($tourne -and ($age -le $script:EtatFraisS))) { return [pscustomobject]@{ Etat = $f.Etat; Depuis = $f.Depuis; Mission = $f.Mission; Joueurs = $f.Joueurs } }
    if (($Verrou -ceq 'libre') -or ($Verrou -ceq 'absent')) {
        $depuis = $null
        if ($null -ne $DernierLog) { $depuis = Format-EtatDate -Date $DernierLog }
        return [pscustomobject]@{ Etat = 'dcs-arrete'; Depuis = $depuis; Mission = $null; Joueurs = $null }
    }
    if ($Verrou -ceq 'tenu') {
        if ($tourne -and ($age -le $script:EtatVieuxS)) { return [pscustomobject]@{ Etat = $f.Etat; Depuis = $f.Depuis; Mission = $f.Mission; Joueurs = $f.Joueurs } }
        if (($null -ne $f) -and ($f.Etat -ceq 'mission-arretee')) { return [pscustomobject]@{ Etat = 'mission-arretee'; Depuis = $f.Depuis; Mission = $null; Joueurs = $null } }
    }
    return [pscustomobject]@{ Etat = 'inconnu'; Depuis = $null; Mission = $null; Joueurs = $null }
}

# ------------------------------------------------------------------ la cause d'un etat inconnu (1.10.0)
function Read-EtatDebut {
    param([string]$Chemin, [int]$Max)
    # les premiers octets d'un fichier ($Max au plus), sans gener qui l'ecrit ou le retire ; $null s'il manque ou ne se lit pas
    $fs = $null
    try {
        if (-not [System.IO.File]::Exists($Chemin)) { return $null }
        $fs = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete))
        $buf = New-Object byte[] $Max
        $lu = 0
        while ($lu -lt $buf.Length) {
            $n = $fs.Read($buf, $lu, $buf.Length - $lu)
            if ($n -le 0) { break }
            $lu += $n
        }
        $res = New-Object byte[] $lu
        [System.Array]::Copy($buf, $res, $lu)
        return , $res
    }
    catch { return $null }
    finally { if ($null -ne $fs) { $fs.Dispose() } }
}

function ConvertFrom-EtatErreur {
    param([string]$Texte)
    # la ligne de erreur.txt : RRERREUR, 1, instant, version du noyau, etape, message, fin ; $null si elle est hors forme ou incomplete
    $l = $Texte.TrimEnd([char[]]@("`r", "`n"))
    if ($l.IndexOf("`n") -ge 0) { return $null }
    $c = $l.Split([char]9)
    if (($c.Length -ne 7) -or ($c[0] -cne 'RRERREUR') -or ($c[1] -cne '1') -or ($c[6] -cne 'fin')) { return $null }
    $instant = ConvertTo-EtatDate -Texte $c[2]
    if (($null -eq $instant) -or ($script:EtatEtapes -cnotcontains $c[4])) { return $null }
    return [pscustomobject]@{ Instant = $instant; Version = $c[3]; Etape = $c[4]; Message = $c[5] }
}

function Read-EtatErreur {
    param([string]$Chemin)
    # erreur.txt conforme, ou $null ; hors forme : une relecture 100 ms plus tard (le hook le reecrit en entier)
    for ($essai = 0; $essai -lt 2; $essai++) {
        if ($essai -gt 0) { [System.Threading.Thread]::Sleep($script:EtatRelectureMs) }
        if (-not [System.IO.File]::Exists($Chemin)) { return $null }
        $o = Read-EtatDebut -Chemin $Chemin -Max $script:EtatLigneMax
        if ($null -eq $o) { continue }
        $r = ConvertFrom-EtatErreur -Texte ((New-Object System.Text.UTF8Encoding($false)).GetString([byte[]]$o))
        if ($null -ne $r) { return $r }
    }
    return $null
}

function Test-EtatChemin {
    param([string]$Instance)
    # vrai si l'instance, Logs, ReadyRoom ou etat est un lien ou une jonction, ou refuse de dire ce qu'il est
    $p = $Instance
    if (Test-EtatLien -Chemin $p) { return $true }
    foreach ($s in 'Logs', 'ReadyRoom', 'etat') {
        $p = [System.IO.Path]::Combine($p, $s)
        if (Test-EtatLien -Chemin $p) { return $true }
    }
    return $false
}

function Get-EtatDernierLog {
    param([string]$Instance)
    # la ligne H du dernier .rrlog de l'instance, par date d'ecriture : { Version (4e colonne, '' a defaut) ; Instant (le debut ecrit, ou $null) ;
    # Lancement : vrai si cet instant est celui du debut de la mission (partie 1), faux pour une partie coupee en route }. 4 Kio lus, une fois par passage.
    if ($script:EtatNoyaux.ContainsKey($Instance)) { return $script:EtatNoyaux[$Instance] }
    $res = [pscustomobject]@{ Version = ''; Instant = $null; Lancement = $false }
    try {
        $logs = [System.IO.Path]::Combine($Instance, 'Logs')
        $rr = [System.IO.Path]::Combine($logs, 'ReadyRoom')
        if (-not ((Test-EtatLien -Chemin $Instance) -or (Test-EtatLien -Chemin $logs) -or (Test-EtatLien -Chemin $rr))) {
            $dernier = $null
            foreach ($f in (New-Object System.IO.DirectoryInfo($rr)).GetFiles('*.rrlog')) {
                if (($f.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
                if (($null -eq $dernier) -or ($f.LastWriteTimeUtc -gt $dernier.LastWriteTimeUtc)) { $dernier = $f }
            }
            if ($null -ne $dernier) {
                $o = Read-EtatDebut -Chemin $dernier.FullName -Max $script:EtatLigneMax
                if ($null -ne $o) {
                    $c = ([System.Text.Encoding]::GetEncoding(28591).GetString([byte[]]$o) -split "`n")[0].TrimEnd("`r").Split([char]9)
                    if (($c.Length -ge 4) -and ($c[0] -ceq 'H') -and ($c[1] -ceq 'rrlog') -and ($c[3] -match $script:EtatVersionForme)) {
                        $res.Version = $c[3]
                        if ($c.Length -ge 11) { $res.Instant = ConvertTo-EtatDate -Texte $c[8]; $res.Lancement = ($c[10] -ceq '1') }
                    }
                }
            }
        }
    }
    catch { $res = [pscustomobject]@{ Version = ''; Instant = $null; Lancement = $false } }
    $script:EtatNoyaux[$Instance] = $res
    return $res
}

function Get-EtatNoyau {
    param([string]$Instance)
    # la version du noyau du dernier .rrlog de l'instance ; '' a defaut
    return (Get-EtatDernierLog -Instance $Instance).Version
}

function Get-EtatCause {
    param([string]$Instance, [string]$Verrou, $Ligne, [DateTime]$Maintenant)
    # pour un etat inconnu seulement : la premiere cause qui s'applique
    try {
        if (Test-EtatChemin -Instance $Instance) { return 'dossier' }
        if ($Verrou -ceq 'illisible') { return 'illisible' }
        $err = Read-EtatErreur -Chemin ([System.IO.Path]::Combine($Instance, 'Logs', 'ReadyRoom', 'etat', 'erreur.txt'))
        if ($null -ne $err) {
            $age = ($Maintenant - $err.Instant).TotalSeconds
            if (($age -le $script:EtatErreurFraisS) -and ($age -ge - $script:EtatFuturS)) { return 'erreur-hook' }
        }
        if (($null -ne $Ligne) -and (($Ligne.Etat -ceq 'en-cours') -or ($Ligne.Etat -ceq 'en-pause')) -and (($Maintenant - $Ligne.Instant).TotalSeconds -gt $script:EtatVieuxS)) { return 'fige' }
        $noyau = Get-EtatNoyau -Instance $Instance
        if (($noyau.Length -gt 0) -and ((New-Object System.Version($noyau)) -lt $script:EtatNoyauCause)) { return 'attend-mission' }
    }
    catch { Write-EtatUneFois 'cause' ('cause illisible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
    return 'sans-fichier'
}

# ------------------------------------------------------------------ la version de l'agent, instance par instance (1.11.0)
function Read-EtatApi {
    param([string]$Instance)
    # etat\api.txt, que le noyau (1.10.0 et au-dela) ecrit a son chargement : RRAPI, 1, instant, version, ..., fin ; $null s'il manque ou ne se lit pas
    try {
        if (Test-EtatChemin -Instance $Instance) { return $null }
        $o = Read-EtatDebut -Chemin ([System.IO.Path]::Combine($Instance, 'Logs', 'ReadyRoom', 'etat', 'api.txt')) -Max $script:EtatLigneMax
        if ($null -eq $o) { return $null }
        $c = (((New-Object System.Text.UTF8Encoding($false)).GetString([byte[]]$o)) -split "`n")[0].TrimEnd("`r").Split([char]9)
        if (($c.Length -lt 5) -or ($c[0] -cne 'RRAPI') -or ($c[1] -cne '1') -or ($c[$c.Length - 1] -cne 'fin') -or ($c[3] -notmatch $script:EtatVersionForme)) { return $null }
        return [pscustomobject]@{ Version = $c[3]; Instant = (ConvertTo-EtatDate -Texte $c[2]); Lancement = $true }
    }
    catch { return $null }
}

function Read-EtatPose {
    param([string]$Instance)
    # le noyau pose dans l'instance : { Version ; Instant de la pose ($null s'il ne se sait pas) } ; $null s'il ne se lit pas. Rien a travers un lien ou une jonction.
    try {
        foreach ($chemin in @(@('Scripts', 'Hooks', 'readyroom_agent.lua'), @('Scripts', 'ReadyRoom', 'readyroom_agent_noyau.lua'), @('Scripts', 'ReadyRoom', 'readyroom_agent_reglages.lua'))) {
            $p = $Instance
            if (Test-EtatLien -Chemin $p) { return $null }
            foreach ($s in $chemin) {
                $p = [System.IO.Path]::Combine($p, $s)
                if (Test-EtatLien -Chemin $p) { return $null }
            }
        }
        $a = Get-AgentInstance -Instance ([pscustomobject]@{ Chemin = $Instance })
        if (($null -eq $a.Version) -or ($a.Version -notmatch $script:EtatVersionForme)) { return $null }
        $fichier = $a.Hook          # l'agent d'un seul fichier (1.0.0) ; sinon le noyau
        if ($null -ne $a.Chargeur) { $fichier = $a.Noyau }
        $instant = $null
        $fi = New-Object System.IO.FileInfo($fichier)
        if ($fi.Exists) {
            # la plus tardive des deux dates : un fichier copie a la main garde la date d'ecriture de l'original
            $instant = $fi.LastWriteTimeUtc
            if ($fi.CreationTimeUtc -gt $instant) { $instant = $fi.CreationTimeUtc }
        }
        return [pscustomobject]@{ Version = $a.Version; Instant = $instant }
    }
    catch { return $null }
}

function Get-EtatVersions {
    param([string]$Instance, [string]$Etat, [string]$Verrou, [DateTime]$Maintenant)
    # { Service : le noyau qui tourne ; Pose : le noyau pose ; Attend : mission, demarrage, echec }, $null quand DCS est arrete (Service) ou qu'on ne sait pas
    $res = [pscustomobject]@{ Service = $null; Pose = $null; Attend = $null }
    try {
        $pose = Read-EtatPose -Instance $Instance
        if ($null -ne $pose) { $res.Pose = $pose.Version }
        if ($Etat -ceq 'dcs-arrete') {
            if ($null -ne $pose) { $res.Attend = 'demarrage' }
            return $res
        }
        if (($Etat -ceq 'inconnu') -and ($Verrou -cne 'tenu')) { return $res }          # on ne sait pas si DCS tourne
        $limite = $Maintenant.AddSeconds($script:EtatFuturS)
        $sources = @(foreach ($s in @((Read-EtatApi -Instance $Instance), (Get-EtatDernierLog -Instance $Instance))) {
                if (($null -ne $s) -and ($s.Version.Length -gt 0) -and ($null -ne $s.Instant) -and ($s.Instant -le $limite)) { $s }
            })
        $recente = $null
        foreach ($s in $sources) { if (($null -eq $recente) -or ($s.Instant -gt $recente.Instant)) { $recente = $s } }
        if ($null -eq $recente) { return $res }
        $res.Service = $recente.Version
        if (($null -eq $pose) -or ($res.Service -ceq $pose.Version)) { return $res }
        $res.Attend = 'mission'
        foreach ($s in $sources) {
            # " echec " : une mission (ou DCS) a charge l'ancien noyau apres la pose ; jamais sur un doute
            if ($s.Lancement -and ($s.Version -ceq $res.Service) -and ($null -ne $pose.Instant) -and (($s.Instant - $pose.Instant).TotalSeconds -gt $script:EtatMargePoseS)) { $res.Attend = 'echec' }
        }
    }
    catch { Write-EtatUneFois 'version' ('version illisible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
    return $res
}

# ------------------------------------------------------------------ le nom du serveur
function Get-EtatNom {
    param([string]$Instance)
    # le nom du serveur de serverSettings.lua, lu par le calque charge dans une portee a part (rien de son etat ne vient ici) ; une fois par passage ; $null a defaut.
    # Seul le nom sort de la fonction du calque : ni le mot de passe du serveur, ni aucun contenu du fichier.
    if ($script:EtatNoms.ContainsKey($Instance)) { return $script:EtatNoms[$Instance] }
    $nom = $null
    try {
        if ($null -eq $script:EtatCalque) {
            $script:EtatCalque = New-Module -ArgumentList (Join-Path $PSScriptRoot 'readyroom_calque.ps1') -ScriptBlock { param($f) $ErrorActionPreference = 'Stop'; . $f; Export-ModuleMember }
        }
        $r = & $script:EtatCalque { param($d) Get-CalqueNomServeurDcs -Candidats @($d) } $Instance
        if ($r.Ok -and ($r.Nom.Length -gt 0)) { $nom = Limit-EtatTexte -Texte $r.Nom }
    }
    catch { $nom = $null }
    $script:EtatNoms[$Instance] = $nom
    return $nom
}

function Limit-EtatTexte {
    param([string]$Texte)
    # 100 caracteres au plus, sans couper une paire de substitution
    if ($Texte.Length -le $script:EtatTexteMax) { return $Texte }
    $n = $script:EtatTexteMax
    if ([char]::IsHighSurrogate($Texte[$n - 1])) { $n-- }
    return $Texte.Substring(0, $n)
}

# ------------------------------------------------------------------ le releve et le JSON
function Get-EtatReleve {
    param($Cfg)
    # toutes les instances ou l'agent est installe, arretees comprises ; rend des { Cle ; Nom ; Etat ; Depuis ; Mission ; Joueurs ; Cause ('' hors inconnu) ;
    # AgentService ; AgentPose ; AgentAttend ($null : voir Get-EtatVersions) }
    $res = New-Object System.Collections.ArrayList
    foreach ($i in @(Get-InstancesAvecAgent -Racine (Get-RacineSavedGames -Cfg $Cfg) -DossierEnregistrements $Cfg.Dossier)) {
        if ($i.Nom.Length -gt $script:EtatCleMax) {
            Write-EtatUneFois 'cle' ('instance non envoyee : nom de dossier de plus de ' + $script:EtatCleMax + ' caracteres')
            continue
        }
        $e = [pscustomobject]@{ Etat = 'inconnu'; Depuis = $null; Mission = $null; Joueurs = $null }
        $ligne = $null
        $verrou = ''
        try {
            $logs = [System.IO.Path]::Combine($i.Chemin, 'Logs')
            $log = [System.IO.Path]::Combine($logs, 'dcs.log')
            $ligne = Read-EtatFichier -Chemin ([System.IO.Path]::Combine($logs, 'ReadyRoom', 'etat', 'etat.txt'))
            $verrou = Get-EtatVerrou -Chemin $log
            $dernier = $null
            if ($verrou -cne 'absent') { $dernier = [System.IO.File]::GetLastWriteTimeUtc($log) }
            $e = Get-EtatInstance -Ligne $ligne -Verrou $verrou -DernierLog $dernier -Maintenant ([DateTime]::UtcNow)
        }
        catch { Write-EtatUneFois 'lecture' ('instance illisible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
        $mission = $null
        if ($null -ne $e.Mission) {
            $m = [regex]::Match([string]$e.Mission, '[^/\\]*\z').Value
            if ($m.Length -gt 0) { $mission = Limit-EtatTexte -Texte $m }
        }
        $cause = ''
        if ($e.Etat -ceq 'inconnu') { $cause = Get-EtatCause -Instance $i.Chemin -Verrou $verrou -Ligne $ligne -Maintenant ([DateTime]::UtcNow) }
        $ligneReleve = [pscustomobject]@{ Cle = $i.Nom; Nom = (Get-EtatNom -Instance $i.Chemin); Etat = $e.Etat; Depuis = $e.Depuis; Mission = $mission; Joueurs = $e.Joueurs; Cause = $cause; AgentService = $null; AgentPose = $null; AgentAttend = $null }
        $v = Get-EtatVersions -Instance $i.Chemin -Etat $e.Etat -Verrou $verrou -Maintenant ([DateTime]::UtcNow)
        $ligneReleve.AgentService = $v.Service
        $ligneReleve.AgentPose = $v.Pose
        $ligneReleve.AgentAttend = $v.Attend
        # la case " Piloter le serveur " cochee (1.11.0) : pilotable, vrai quand le hook qui sait piloter a donne signe de vie depuis 30 s au plus
        $case = $Cfg.PSObject.Properties['PilotageServeur']
        if (($null -ne $case) -and $case.Value) {
            $pret = $false
            if ($null -ne (Get-Command -Name 'Test-PilPilotable' -CommandType Function -ErrorAction SilentlyContinue)) { $pret = [bool](Test-PilPilotable -Instance $i.Chemin) }
            $ligneReleve | Add-Member -NotePropertyName 'Pilotable' -NotePropertyValue $pret
            if ($null -ne (Get-Command -Name 'Get-PilPauseAuto' -CommandType Function -ErrorAction SilentlyContinue)) {
                $pa = Get-PilPauseAuto -Instance $i.Chemin -NoyauPose $v.Pose -NoyauService $v.Service          # la pause automatique (1.12.0) : $null, la cle est absente
                if ($null -ne $pa) { $ligneReleve | Add-Member -NotePropertyName 'PauseAuto' -NotePropertyValue $pa }
            }
        }
        $null = $res.Add($ligneReleve)
    }
    return @($res.ToArray())
}

function ConvertTo-EtatJsonTexte {
    param($Texte)
    # une chaine JSON entre guillemets (les caracteres hors ASCII restent tels quels : le corps part en UTF-8), ou null
    if ($null -eq $Texte) { return 'null' }
    $sb = New-Object System.Text.StringBuilder
    $null = $sb.Append('"')
    foreach ($ch in ([string]$Texte).ToCharArray()) {
        $n = [int]$ch
        if (($n -eq 34) -or ($n -eq 92)) { $null = $sb.Append('\').Append($ch) }
        elseif ($n -lt 32) { $null = $sb.Append('\u').Append($n.ToString('x4')) }
        else { $null = $sb.Append($ch) }
    }
    $null = $sb.Append('"')
    return $sb.ToString()
}

function ConvertTo-EtatInstancesJson {
    param($Releve)
    # le tableau "instances" : sa forme est aussi la signature de l'etat (tout sauf releve_le)
    $l = @(foreach ($i in @($Releve)) {
            $joueurs = 'null'
            if ($null -ne $i.Joueurs) { $joueurs = [string][int]$i.Joueurs }
            $cause = ''          # la cle n'existe que pour un etat inconnu ; elle fait partie de la signature
            $pc = $i.PSObject.Properties['Cause']
            if (($i.Etat -ceq 'inconnu') -and ($null -ne $pc) -and ([string]$pc.Value).Length -gt 0) { $cause = ',"cause":' + (ConvertTo-EtatJsonTexte $pc.Value) }
            $pp = $i.PSObject.Properties['Pilotable']          # la cle n'existe que case cochee ; elle fait partie de la signature
            if ($null -ne $pp) { $cause += ',"pilotable":' + ([string][bool]$pp.Value).ToLowerInvariant() }
            $pr = $i.PSObject.Properties['PauseAuto']          # de meme pour la regle de la pause automatique
            if ($null -ne $pr) { $cause += ',"pause_auto":' + (ConvertTo-EtatJsonTexte $pr.Value) }
            foreach ($k in @(@('agent_service', 'AgentService'), @('agent_pose', 'AgentPose'), @('agent_attend', 'AgentAttend'))) {          # toujours la ; dans la signature
                $pv = $i.PSObject.Properties[$k[1]]
                $val = $null
                if ($null -ne $pv) { $val = $pv.Value }
                $cause += ',"' + $k[0] + '":' + (ConvertTo-EtatJsonTexte $val)
            }
            '{"cle":' + (ConvertTo-EtatJsonTexte $i.Cle) + ',"nom":' + (ConvertTo-EtatJsonTexte $i.Nom) + ',"etat":' + (ConvertTo-EtatJsonTexte $i.Etat) +
            ',"depuis":' + (ConvertTo-EtatJsonTexte $i.Depuis) + ',"mission":' + (ConvertTo-EtatJsonTexte $i.Mission) + ',"joueurs":' + $joueurs + $cause + '}'
        })
    return '[' + ($l -join ',') + ']'
}

# ------------------------------------------------------------------ l'envoi
function Send-EtatReleve {
    param([string]$Instances, [double]$DelaiS)
    # un POST de l'etat ; vrai s'il est retenu (200 et un id conforme)
    $adresse = Get-OrdresAdresse -AdresseRrlog $script:EtatCfg.Adresse
    if ($null -eq $adresse) {
        $script:EtatArret = $true
        Write-EtatUneFois 'adresse' 'adresse sans /rrlog final : etat non envoye'
        return $false
    }
    $adresse = $adresse.Substring(0, $adresse.Length - 'ordres'.Length) + 'etat'
    $version = Get-OrdresVersion -Paquet $script:EtatPaquet
    $json = '{"format":1,"version":' + (ConvertTo-EtatJsonTexte $version) + ',"releve_le":"' + (Format-EtatDate -Date ([DateTime]::UtcNow)) + '","instances":' + $Instances + '}'
    if ($script:OrdresUtf8.GetByteCount($json) -gt $script:EtatCorpsMax) {
        $script:EtatRefusee = $Instances
        Write-EtatUneFois 'taille' 'etat de plus de 64 Kio : non envoye'
        return $false
    }
    # des que le POST part, l'id et l'etat retenus sont oublies : sans un 200 conforme, on ne sait plus ce que la Ready Room a
    $script:EtatId = ''
    $script:EtatSignature = ''
    $appels = $script:OrdresAppels
    $r = Invoke-OrdresRequete -Methode 'POST' -Adresse $adresse -Cfg $script:EtatCfg -Version $version -Json $json -DelaiS $DelaiS -LireCorps
    $script:OrdresAppels = $appels          # le compte du canal ne porte que les ordres
    $code = $r.Code
    if ($code -eq 200) {
        $id = ''
        try {
            $o = ConvertFrom-Json -InputObject ($script:OrdresUtf8.GetString([byte[]]$r.Octets))
            $p = $o.PSObject.Properties['id']
            if (($null -ne $p) -and ($p.Value -is [string]) -and ([regex]::IsMatch([string]$p.Value, '\A[A-Za-z0-9-]{1,64}\z'))) { $id = [string]$p.Value }
        }
        catch { $id = '' }
        if ($id.Length -eq 0) {
            Write-EtatUneFois 'sans-id' 'reponse 200 sans identifiant conforme : rien de retenu'
            return $false
        }
        $script:EtatId = $id
        $script:EtatSignature = $Instances
        return $true
    }
    if (($code -eq 404) -or ($code -eq 401) -or ($code -eq 403)) {
        $script:EtatArret = $true
        Write-EtatUneFois ([string]$code) ('reponse ' + $code + ' : plus d envoi de l etat dans ce passage')
    }
    elseif (($code -eq 413) -or ($code -eq 422)) {
        $script:EtatRefusee = $Instances
        Write-EtatUneFois ([string]$code) ('reponse ' + $code + ' : cet etat ne repart pas')
    }
    elseif ($code -eq 0) { Write-EtatUneFois 'muet' ('aucune reponse (' + $r.Erreur + ') : au releve suivant') }
    else { Write-EtatUneFois ([string]$code) ('reponse ' + $code + ' : au releve suivant') }
    return $false
}

# ------------------------------------------------------------------ les deux moments
function Invoke-EtatDepart {
    param($Cfg, [string]$Paquet)
    # au depart du passage : l'interrupteur des hooks, un releve, un POST. Jamais une erreur ne sort d'ici.
    try {
        $script:EtatCfg = $Cfg
        $script:EtatPaquet = $Paquet
        if (-not $script:MajDispo) {
            $script:EtatArret = $true
            Write-EtatLog 'etat indisponible : readyroom_maj.ps1 ne se charge pas'
            return
        }
        foreach ($i in @(Get-InstancesAvecAgent -Racine (Get-RacineSavedGames -Cfg $Cfg) -DossierEnregistrements $Cfg.Dossier)) {
            try { Initialize-EtatDossier -Instance $i.Chemin }
            catch { Write-EtatUneFois 'dossier' ('dossier etat non cree : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
        }
        $releve = @(Get-EtatReleve -Cfg $Cfg)
        if ($releve.Count -eq 0) { Write-EtatUneFois 'aucune' $script:EtatLigneAucune; return }          # jamais une liste vide
        if (Send-EtatReleve -Instances (ConvertTo-EtatInstancesJson -Releve $releve) -DelaiS $script:EtatDelaiPostS) {
            $n = @{ 'en-cours' = 0; 'en-pause' = 0; 'mission-arretee' = 0; 'dcs-arrete' = 0; 'inconnu' = 0 }
            foreach ($i in $releve) { $n[$i.Etat]++ }
            Write-EtatLog ('etat envoye : ' + $releve.Count + ' instances (' + $n['en-cours'] + ' en cours, ' + $n['en-pause'] + ' en pause, ' + $n['mission-arretee'] + ' sans mission, ' +
                $n['dcs-arrete'] + ' arretees, ' + $n['inconnu'] + ' inconnues)')
        }
    }
    catch { Write-EtatUneFois 'erreur' ('erreur : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
}

function Invoke-EtatCanal {
    # avant chaque GET du canal : un releve ; rend les en-tetes a ajouter au GET, ou $null. Jamais une erreur ne sort d'ici.
    try {
        if ($script:EtatArret -or ($null -eq $script:EtatCfg)) { return $null }
        # le POST ne part que s'il laisse au GET son delai minimal (285 s - 20 s = 265 s) ; au-dela du dernier GET, rien
        $reste = $script:OrdresReseauFinS - $script:OrdresGetMinS - $script:Debut.Elapsed.TotalSeconds
        if ($reste -lt 0) { return $null }
        $releve = @(Get-EtatReleve -Cfg $script:EtatCfg)
        if ($releve.Count -eq 0) { Write-EtatUneFois 'aucune' $script:EtatLigneAucune; return $null }     # ni POST ni en-tete
        $instances = ConvertTo-EtatInstancesJson -Releve $releve
        if ($instances -cne $script:EtatSignature) {
            if ($instances -ceq $script:EtatRefusee) { return $null }
            $delai = [Math]::Min([double]$script:EtatDelaiPostS, $script:OrdresReseauFinS - $script:OrdresGetMinS - $script:Debut.Elapsed.TotalSeconds)
            if ($delai -lt $script:OrdresPostMinS) { return $null }
            if (-not (Send-EtatReleve -Instances $instances -DelaiS $delai)) { return $null }
            $script:EtatEnvois++
        }
        if ($script:EtatId.Length -eq 0) { return $null }
        return @{ 'X-RR-Agent-Etat' = $script:EtatId }
    }
    catch {
        Write-EtatUneFois 'erreur' ('erreur : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name)
        return $null
    }
}

function Write-EtatBilan {
    if ($script:EtatEnvois -gt 0) { Write-EtatLog ([string]$script:EtatEnvois + ' envois pendant le canal') }
}
