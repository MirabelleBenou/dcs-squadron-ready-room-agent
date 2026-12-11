# noyau.ps1 -- assistant de l'agent Ready Room -- v1.2.0 -- 11 décembre 2026
# Toute la logique de l'assistant (detection, etats, installation, desinstallation, sonde, passe, diagnostic), SANS WinForms.
# Charge par '.' (dot-source) par assistant.ps1 (la fenetre, une couche mince) et par le banc (banc/assistant/).
# Windows PowerShell 5.1 et PowerShell 7, sans module. Fichier en UTF-8 avec BOM (les textes accentues sont dans textes.ps1).
# Ce que ce fichier ne fait jamais : evaluer du texte comme du code, telecharger quoi que ce soit, changer la strategie
# d'execution, ecrire au registre, a la strategie de groupe ou au pare-feu. Le planificateur ne s'atteint que par
# installer_envoi.ps1 (sauf le lancement de la tache et les lectures).

# ====================================================================================================================
# PLATEFORME (debut) : les seuls appels propres a Windows. Le banc remplace cette zone, de la ligne PLATEFORME (debut) a la
# ligne PLATEFORME (fin), par des doublures qui enregistrent leurs appels (banc/assistant/doublures.ps1).
# ====================================================================================================================
#region PLATEFORME
function Get-IdentiteSession {
    # le compte de la session courante (DOMAINE\compte), avant toute elevation
    return [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
}

function Get-ProfilDuCompte {
    param([string]$Compte)
    # Le profil d'un compte se trouve par son SID (cle ProfileList, sinon Win32_UserProfile), jamais par $env:USERPROFILE :
    # celui du processus eleve peut etre le profil d'un autre compte (administrateur saisi dans l'invite UAC).
    $sid = $null
    try {
        $nt = New-Object System.Security.Principal.NTAccount($Compte)
        $sid = $nt.Translate([System.Security.Principal.SecurityIdentifier]).Value
    }
    catch { return $null }
    try {
        $cle = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\' + $sid
        $p = Get-ItemProperty -LiteralPath $cle -Name 'ProfileImagePath' -ErrorAction Stop
        $chemin = [System.Environment]::ExpandEnvironmentVariables([string]$p.ProfileImagePath)
        if ([System.IO.Directory]::Exists($chemin)) { return $chemin }
    }
    catch { }
    try {
        $w = Get-CimInstance -ClassName Win32_UserProfile -Filter ("SID='" + $sid + "'") -ErrorAction Stop
        if (($null -ne $w) -and [System.IO.Directory]::Exists([string]$w.LocalPath)) { return [string]$w.LocalPath }
    }
    catch { }
    return $null
}

function Get-SavedGamesRegistre {
    param([string]$Compte)
    # La valeur BRUTE (non developpee) de l'emplacement de « Saved Games » dans le registre du compte, ou $null :
    # HKEY_USERS\<SID>\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders, valeur {4C5C32FF-...}.
    # Jamais developpee ici : le processus eleve peut appartenir a un autre compte, son %USERPROFILE% n'est pas celui du compte.
    # Lecture seule (OpenSubKey sans droit d'ecriture) ; ruche, cle ou valeur absente, toute erreur : $null, sans message.
    $cle = $null
    try {
        $nt = New-Object System.Security.Principal.NTAccount($Compte)
        $sid = $nt.Translate([System.Security.Principal.SecurityIdentifier]).Value
        $cle = [Microsoft.Win32.Registry]::Users.OpenSubKey($sid + '\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders', $false)
        if ($null -eq $cle) { return $null }
        $v = $cle.GetValue('{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        if (($null -eq $v) -or ([string]::IsNullOrWhiteSpace([string]$v))) { return $null }
        return [string]$v
    }
    catch { return $null }
    finally { if ($null -ne $cle) { try { $cle.Close() } catch { } } }
}

function Get-ProcessusDcs {
    # les processus DCS ou DCS_server : Nom, Compte (si Windows le donne), DebutUtc (si Windows le donne)
    $liste = @()
    try { $liste = @(Get-Process -Name 'DCS', 'DCS_server' -IncludeUserName -ErrorAction Stop) }
    catch {
        try { $liste = @(Get-Process -Name 'DCS', 'DCS_server' -ErrorAction SilentlyContinue) }
        catch { $liste = @() }
    }
    foreach ($p in $liste) {
        $debut = $null
        try { $debut = $p.StartTime.ToUniversalTime() } catch { }
        $compte = ''
        try { if ($null -ne $p.UserName) { $compte = [string]$p.UserName } } catch { }
        [pscustomobject]@{ Nom = [string]$p.ProcessName; Compte = $compte; DebutUtc = $debut }
    }
}

function Get-TacheEnvoi {
    param([string]$Nom)
    # La tache planifiee, lue. Lisible = faux si Windows refuse la lecture (droits) ou si le planificateur est absent.
    $o = [pscustomobject]@{
        Lisible = $true; Existe = $false; Etat = ''; Compte = ''; Connexion = ''; Execute = ''; Arguments = ''
        DernierResultat = $null; DernierLancementUtc = $null; ProchainLancementUtc = $null
    }
    $err = $null
    $t = $null
    try { $t = Get-ScheduledTask -TaskName $Nom -ErrorAction SilentlyContinue -ErrorVariable err }
    catch {
        $o.Lisible = $false
        return $o
    }
    if ($null -eq $t) {
        foreach ($e in @($err)) {
            if (($null -ne $e) -and ($e.CategoryInfo.Category -ne 'ObjectNotFound')) { $o.Lisible = $false }
        }
        return $o
    }
    $o.Existe = $true
    $o.Etat = [string]$t.State
    $o.Compte = [string]$t.Principal.UserId
    $o.Connexion = [string]$t.Principal.LogonType
    $actions = @($t.Actions)
    if ($actions.Count -gt 0) {
        $o.Execute = [string]$actions[0].Execute
        $o.Arguments = [string]$actions[0].Arguments
    }
    try {
        $i = Get-ScheduledTaskInfo -TaskName $Nom -ErrorAction Stop
        $o.DernierResultat = [int64]$i.LastTaskResult
        if ($i.LastRunTime.Year -ge 2000) { $o.DernierLancementUtc = $i.LastRunTime.ToUniversalTime() }
        if ($i.NextRunTime.Year -ge 2000) { $o.ProchainLancementUtc = $i.NextRunTime.ToUniversalTime() }
    }
    catch { }
    return $o
}

function Start-TacheEnvoiEtAttendre {
    param([string]$Nom, [int]$DelaiS)
    # Lance la tache et attend qu'elle revienne a l'etat pret. Vrai si elle est revenue ; faux si le delai est atteint.
    Start-ScheduledTask -TaskName $Nom -ErrorAction Stop
    $fin = [DateTime]::UtcNow.AddSeconds($DelaiS)
    $attenteMax = [DateTime]::UtcNow.AddSeconds(3)    # juste apres le lancement, la tache peut encore se lire « prete »
    $vue = $false
    while ([DateTime]::UtcNow -lt $fin) {
        $etat = [string](Get-ScheduledTask -TaskName $Nom -ErrorAction Stop).State
        if ($etat -eq 'Running') { $vue = $true }
        elseif ($vue -or ([DateTime]::UtcNow -ge $attenteMax)) { return $true }
        Wait-Court -Ms 500
    }
    return $false
}

function Get-HeurePoseFichier {
    param([string]$Chemin)
    # L'heure ou un fichier a ete pose : la plus recente de sa creation et de sa derniere ecriture (une copie garde la date
    # d'ecriture de la source, mais cree le fichier a l'instant de la copie).
    $fi = New-Object System.IO.FileInfo($Chemin)
    $a = $fi.CreationTimeUtc
    $b = $fi.LastWriteTimeUtc
    if ($a -gt $b) { return $a }
    return $b
}

function Get-CheminPsscripts {
    $racine = [System.Environment]::GetEnvironmentVariable('SystemRoot')
    if ([string]::IsNullOrEmpty($racine)) { return $null }
    return [System.IO.Path]::Combine($racine, 'System32', 'GroupPolicy', 'Machine', 'Scripts', 'psscripts.ini')
}

function Get-InfosMachine {
    $win = ''
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        $win = ([string]$os.Caption).Trim() + ' ' + [string]$os.Version + ' (build ' + [string]$os.BuildNumber + ')'
    }
    catch { $win = [string][System.Environment]::OSVersion }
    $politiques = @()
    try {
        foreach ($e in @(Get-ExecutionPolicy -List)) {
            $sc = [string]$e.Scope
            if ((($sc -eq 'MachinePolicy') -or ($sc -eq 'UserPolicy')) -and ([string]$e.ExecutionPolicy -ne 'Undefined')) {
                $politiques += ($sc + '=' + [string]$e.ExecutionPolicy)
            }
        }
    }
    catch { }
    return [pscustomobject]@{
        Machine    = [System.Environment]::MachineName
        Windows    = $win
        PowerShell = $PSVersionTable.PSVersion.ToString()
        Politiques = @($politiques)
    }
}

function Wait-Court {
    param([int]$Ms)
    Start-Sleep -Milliseconds $Ms
}
#endregion PLATEFORME
# ====================================================================================================================
# PLATEFORME (fin)
# ====================================================================================================================

# ------------------------------------------------------------------ le contexte et les textes
function Get-LangueWindows {
    try {
        $l = (Get-UICulture).TwoLetterISOLanguageName
        if ($l -eq 'fr') { return 'fr' }
    }
    catch { }
    return 'en'
}

function Get-CheminPreferences {
    param([string]$Paquet)
    return [System.IO.Path]::Combine($Paquet, 'ReadyRoom_Assistant.json')
}

function Get-LangueChoisie {
    # la langue choisie au selecteur de la fenetre : 'fr' ou 'en' ; '' si le fichier est absent, illisible ou ne dit rien de valide
    param([string]$Paquet)
    if ([string]::IsNullOrEmpty($Paquet)) { return '' }
    try {
        $chemin = Get-CheminPreferences -Paquet $Paquet
        if (-not [System.IO.File]::Exists($chemin)) { return '' }
        $texte = [System.IO.File]::ReadAllText($chemin, (New-Object System.Text.UTF8Encoding($false)))
        $o = ConvertFrom-Json -InputObject $texte
        $p = $o.PSObject.Properties['langue']
        if ($null -eq $p) { return '' }
        $v = [string]$p.Value
        if (($v -eq 'fr') -or ($v -eq 'en')) { return $v }
    }
    catch { }
    return ''
}

function Save-LangueChoisie {
    # ecrit {"langue":"fr"} (ou en) a la racine du paquet ; rend $false, sans exception, si l'ecriture echoue
    param([string]$Paquet, [string]$Langue)
    if (($Langue -ne 'fr') -and ($Langue -ne 'en')) { return $false }
    if ([string]::IsNullOrEmpty($Paquet)) { return $false }
    try {
        Write-FichierUtf8 -Chemin (Get-CheminPreferences -Paquet $Paquet) -Texte ('{"langue":"' + $Langue + '"}') -AvecBom $false
        return $true
    }
    catch { return $false }
}

function New-Contexte {
    param([string]$Paquet, [string]$Compte, [string]$Langue)
    if (($Langue -ne 'fr') -and ($Langue -ne 'en')) { $Langue = Get-LangueChoisie -Paquet $Paquet }
    if (($Langue -ne 'fr') -and ($Langue -ne 'en')) { $Langue = Get-LangueWindows }
    $tables = Get-TablesTextes
    return @{
        Paquet   = $Paquet
        Compte   = $Compte
        Langue   = $Langue
        Textes   = $tables[$Langue]
        Sonde    = $null
        NomTache = 'ReadyRoom - envoi'
        Route    = '/api/agent/rrlog'
        Version  = '1.2.0'
    }
}

function Get-Texte {
    param($Ctx, [string]$Cle, [object[]]$Valeurs)
    $t = $Ctx.Textes
    if (-not $t.ContainsKey($Cle)) { return ('[' + $Cle + ']') }
    if (($null -eq $Valeurs) -or ($Valeurs.Length -eq 0)) { return [string]$t[$Cle] }
    return [string]::Format([System.Globalization.CultureInfo]::InvariantCulture, [string]$t[$Cle], $Valeurs)
}

function Get-ErreurInterne {
    param($Ex)
    $e = $Ex
    while ($null -ne $e.InnerException) { $e = $e.InnerException }
    return $e
}

# ------------------------------------------------------------------ configuration (meme texte dans readyroom_envoi.ps1 et installer_envoi.ps1)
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
    return [pscustomobject]@{
        Adresse     = $a
        Jeton       = $res['jeton']
        Dossier     = $d
        SavedGames  = $sg
        PurgeJours  = $nombres['purge_jours']
        StableMin   = $nombres['stable_min']
        BorneS      = $nombres['borne_extinction_s']
    }
}

# ------------------------------------------------------------------ petits outils
function Get-DateIso {
    param([DateTime]$Date)
    return $Date.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
}

function Format-DateLocale {
    param($Date)
    if ($null -eq $Date) { return '-' }
    return ([DateTime]$Date).ToLocalTime().ToString('yyyy-MM-dd HH:mm', [System.Globalization.CultureInfo]::InvariantCulture)
}

function Format-Age {
    param($Ctx, [TimeSpan]$Duree)
    if ($Duree.TotalSeconds -lt 0) { $Duree = [TimeSpan]::Zero }
    if ($Duree.TotalMinutes -lt 1) { return (Get-Texte $Ctx 'age_moins_minute') }
    if ($Duree.TotalHours -lt 1) { $v = [string][int][Math]::Floor($Duree.TotalMinutes) + ' ' + (Get-Texte $Ctx 'u_min') }
    elseif ($Duree.TotalHours -lt 48) { $v = [string][int][Math]::Floor($Duree.TotalHours) + ' ' + (Get-Texte $Ctx 'u_h') + ' ' + ([int]$Duree.Minutes).ToString('00') }
    else { $v = [string][int][Math]::Floor($Duree.TotalDays) + ' ' + (Get-Texte $Ctx 'u_j') }
    return (Get-Texte $Ctx 'age' @($v))
}

function Read-OctetsPartages {
    param([string]$Chemin)
    # lecture entiere en partageant lecture, ecriture et suppression ; $null si le fichier ne se lit pas
    $fs = $null
    try {
        $fs = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete))
        $ms = New-Object System.IO.MemoryStream
        $fs.CopyTo($ms)
        $res = $ms.ToArray()
        $ms.Dispose()
        return , $res
    }
    catch { return $null }
    finally { if ($null -ne $fs) { $fs.Dispose() } }
}

function Read-TexteLatin1 {
    param([string]$Chemin)
    # un octet = un caractere : le texte relu puis reecrit en Latin-1 redonne les memes octets
    $b = Read-OctetsPartages -Chemin $Chemin
    if ($null -eq $b) { return $null }
    return [System.Text.Encoding]::GetEncoding(28591).GetString([byte[]]$b)
}

function Get-FinDeFichier {
    param([string]$Chemin, [int]$Octets)
    # les dernieres lignes d'un fichier (dernier $Octets octets) ; la premiere, peut-etre coupee, est ecartee. $null si illisible.
    $fs = $null
    try {
        $fs = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete))
        $n = [int][Math]::Min($fs.Length, $Octets)
        $coupe = ($fs.Length -gt $n)
        if ($n -eq 0) { return , @() }
        $null = $fs.Seek(-$n, [System.IO.SeekOrigin]::End)
        $tampon = New-Object byte[] $n
        $lu = 0
        while ($lu -lt $n) {
            $k = $fs.Read($tampon, $lu, $n - $lu)
            if ($k -le 0) { break }
            $lu += $k
        }
        $lignes = @(([System.Text.Encoding]::UTF8.GetString($tampon, 0, $lu)) -split "`n")
        $res = New-Object System.Collections.ArrayList
        for ($i = 0; $i -lt $lignes.Count; $i++) {
            if (($i -eq 0) -and $coupe) { continue }
            $l = $lignes[$i].TrimEnd("`r")
            if ($l.Length -gt 0) { $null = $res.Add($l) }
        }
        return , @($res)
    }
    catch { return $null }
    finally { if ($null -ne $fs) { $fs.Dispose() } }
}

function Get-TailleFichier {
    param([string]$Chemin)
    try {
        $fi = New-Object System.IO.FileInfo($Chemin)
        if ($fi.Exists) { return [int64]$fi.Length }
    }
    catch { }
    return [int64]0
}

function Read-LignesDepuis {
    param([string]$Chemin, [int64]$Position)
    # les lignes ecrites apres l'octet $Position (si le fichier est plus court qu'avant : il a tourne, on lit tout)
    $fs = $null
    try {
        $fs = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete))
        if ($fs.Length -lt $Position) { $Position = 0 }
        $null = $fs.Seek($Position, [System.IO.SeekOrigin]::Begin)
        $ms = New-Object System.IO.MemoryStream
        $fs.CopyTo($ms)
        $texte = [System.Text.Encoding]::UTF8.GetString($ms.ToArray())
        $ms.Dispose()
        $res = New-Object System.Collections.ArrayList
        foreach ($l in @($texte -split "`n")) {
            $l = $l.TrimEnd("`r")
            if ($l.Length -gt 0) { $null = $res.Add($l) }
        }
        return $res.ToArray()
    }
    catch { return @() }
    finally { if ($null -ne $fs) { $fs.Dispose() } }
}

function Write-FichierUtf8 {
    param([string]$Chemin, [string]$Texte, [bool]$AvecBom)
    [System.IO.File]::WriteAllText($Chemin, $Texte, (New-Object System.Text.UTF8Encoding($AvecBom)))
}

function ConvertTo-ChaineJson {
    param([string]$S)
    $sb = New-Object System.Text.StringBuilder
    $null = $sb.Append('"')
    foreach ($c in $S.ToCharArray()) {
        $n = [int]$c
        if ($c -eq '"') { $null = $sb.Append('\"') }
        elseif ($c -eq '\') { $null = $sb.Append('\\') }
        elseif ($n -lt 32) { $null = $sb.Append('\u').Append($n.ToString('x4')) }
        else { $null = $sb.Append($c) }
    }
    $null = $sb.Append('"')
    return $sb.ToString()
}

function ConvertTo-NombreJson {
    param([double]$V)
    return $V.ToString('R', [System.Globalization.CultureInfo]::InvariantCulture)
}

function Get-RepertoireDe {
    param([string]$Chemin)
    try { return [System.IO.Path]::GetDirectoryName($Chemin) }
    catch { return $null }
}

function Get-CheminComplet {
    param([string]$Chemin)
    try { return ([System.IO.Path]::GetFullPath($Chemin)).TrimEnd('\', '/') }
    catch { return $Chemin }
}

function Test-MemeChemin {
    param([string]$A, [string]$B)
    if ([string]::IsNullOrEmpty($A) -or [string]::IsNullOrEmpty($B)) { return $false }
    return ([string]::Equals((Get-CheminComplet $A), (Get-CheminComplet $B), [System.StringComparison]::OrdinalIgnoreCase))
}

function Test-MemeCompte {
    param([string]$A, [string]$B)
    # DOMAINE\compte ou compte ; « .\compte » et le nom de la machine valent « compte » local
    if ([string]::IsNullOrEmpty($A) -or [string]::IsNullOrEmpty($B)) { return $false }
    $machine = [System.Environment]::MachineName
    $pa = $A.Split('\')
    $pb = $B.Split('\')
    $ua = $pa[$pa.Length - 1]
    $ub = $pb[$pb.Length - 1]
    if (-not [string]::Equals($ua, $ub, [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
    $da = ''
    if ($pa.Length -gt 1) { $da = $pa[0] }
    $db = ''
    if ($pb.Length -gt 1) { $db = $pb[0] }
    if (($da -eq '.') -or ($da -eq '')) { $da = $machine }
    if (($db -eq '.') -or ($db -eq '')) { $db = $machine }
    return ([string]::Equals($da, $db, [System.StringComparison]::OrdinalIgnoreCase))
}

function Get-ArgumentTache {
    param([string]$Arguments, [string]$Nom)
    # la valeur du parametre -<Nom> dans la ligne de commande de la tache (entre guillemets ou non) ; $null s'il manque
    if ([string]::IsNullOrEmpty($Arguments)) { return $null }
    $m = [regex]::Match($Arguments, '(?i)(?:^|\s)-' + [regex]::Escape($Nom) + '\s+(?:"([^"]*)"|(\S+))')
    if (-not $m.Success) { return $null }
    if ($m.Groups[1].Success) { return $m.Groups[1].Value }
    return $m.Groups[2].Value
}

function ConvertTo-MotifLisible {
    param($Ctx, [string]$Message)
    # le motif de Get-ConfigurationEnvoi (en francais ASCII), dit dans la langue de la fenetre
    $m = $Message -replace '^configuration refusee : ', ''
    if ($m -eq 'fichier absent') { return (Get-Texte $Ctx 'motif_fichier_absent') }
    if ($m -eq 'fichier illisible') { return (Get-Texte $Ctx 'motif_fichier_illisible') }
    if ($m -eq 'JSON invalide') { return (Get-Texte $Ctx 'motif_json') }
    if ($m -eq 'le JSON n est pas un objet') { return (Get-Texte $Ctx 'motif_json') }
    if ($m -like 'cle obligatoire manquante : *') { return (Get-Texte $Ctx 'motif_cle' @($m.Substring(29))) }
    if ($m -like 'valeur hors type ou vide : *') { return (Get-Texte $Ctx 'motif_vide' @($m.Substring(27))) }
    if ($m -like 'valeur hors type : *') { return (Get-Texte $Ctx 'motif_type' @($m.Substring(20))) }
    if ($m -like 'valeur hors limite : *') { return (Get-Texte $Ctx 'motif_limite' @($m.Substring(22))) }
    if ($m -eq 'adresse invalide') { return (Get-Texte $Ctx 'motif_adresse') }
    if ($m -eq 'l adresse doit commencer par https://') { return (Get-Texte $Ctx 'motif_https') }
    if ($m -eq 'adresse avec identifiants') { return (Get-Texte $Ctx 'motif_identifiants') }
    if ($m -like 'jeton : *') { return (Get-Texte $Ctx 'motif_jeton_car') }
    if ($m -eq 'dossier : chemin absolu exige') { return (Get-Texte $Ctx 'motif_dossier_rel') }
    if ($m -eq 'dossier absent') { return (Get-Texte $Ctx 'motif_dossier_absent') }
    if ($m -eq 'saved_games : chemin absolu exige') { return (Get-Texte $Ctx 'motif_sg_rel') }
    if ($m -eq 'saved_games : dossier absent') { return (Get-Texte $Ctx 'motif_sg_absent') }
    return $m
}

function Get-Pire {
    param($Items)
    # Items : des objets Couleur, Titre, Detail. Rend le plus grave (le premier a egalite), avec les details de tous ceux de ce rang.
    $rang = @{ 'rouge' = 3; 'orange' = 2; 'gris' = 1; 'vert' = 0 }
    $meilleur = $null
    foreach ($it in @($Items)) {
        if (($null -eq $meilleur) -or ($rang[$it.Couleur] -gt $rang[$meilleur.Couleur])) { $meilleur = $it }
    }
    $details = @()
    foreach ($it in @($Items)) {
        if (($it.Couleur -eq $meilleur.Couleur) -and ($it.Detail.Length -gt 0)) { $details += $it.Detail }
    }
    return [pscustomobject]@{ Couleur = $meilleur.Couleur; Titre = $meilleur.Titre; Detail = ($details -join ' ') }
}

function New-Item2 {
    param([string]$Couleur, [string]$Titre, [string]$Detail)
    return [pscustomobject]@{ Couleur = $Couleur; Titre = $Titre; Detail = $Detail }
}

function New-Etat {
    param([string]$Cle, [string]$Couleur, [string]$Titre, [string]$Detail, $Faits)
    if ($null -eq $Faits) { $Faits = @() }
    return [pscustomobject]@{ Cle = $Cle; Couleur = $Couleur; Titre = $Titre; Detail = $Detail; Faits = @($Faits) }
}

# ------------------------------------------------------------------ le paquet, l'adresse
function Test-DossierPaquetAdmis {
    param([string]$Dossier)
    # rend $null si le dossier convient, sinon la cle du motif de refus
    if ($Dossier -match '^\\\\') { return 'refus_paquet_reseau' }
    if ($Dossier -match '(?i)[\\/]Program Files( \(x86\))?([\\/]|$)') { return 'refus_paquet_programfiles' }
    if ($Dossier -match '(?i)[\\/]Scripts[\\/]Hooks([\\/]|$)') { return 'refus_paquet_hooks' }
    return $null
}

function Test-EcritureDossier {
    param([string]$Dossier)
    # un fichier d'essai cree puis supprime
    try {
        $f = [System.IO.Path]::Combine($Dossier, ('essai_ecriture_' + [guid]::NewGuid().ToString('N') + '.tmp'))
        [System.IO.File]::WriteAllText($f, 'x')
        [System.IO.File]::Delete($f)
        return $true
    }
    catch { return $false }
}

function ConvertTo-AdresseRoute {
    param($Ctx, [string]$Saisie)
    # rend @{ Ok; Adresse; Motif } : l'adresse de la route, ou le motif du refus (texte dans la langue de la fenetre)
    $a = ([string]$Saisie) -replace '\s', ''
    if ($a.Length -eq 0) { return @{ Ok = $false; Adresse = ''; Motif = (Get-Texte $Ctx 'adr_vide') } }
    if ($a.IndexOf('://') -lt 0) { $a = 'https://' + $a }
    $banc = ($a -match '^http://(127\.0\.0\.1|localhost):[0-9]+([/?#]|$)')
    if ((-not $banc) -and (-not ($a -match '^https://'))) { return @{ Ok = $false; Adresse = ''; Motif = (Get-Texte $Ctx 'adr_https') } }
    if (($a.IndexOf('?') -ge 0) -or ($a.IndexOf('#') -ge 0)) { return @{ Ok = $false; Adresse = ''; Motif = (Get-Texte $Ctx 'adr_requete') } }
    $a = $a.TrimEnd('/')
    if (($a -eq 'https:') -or ($a -eq 'http:') -or ($a -match '^https?:/*$')) { return @{ Ok = $false; Adresse = ''; Motif = (Get-Texte $Ctx 'adr_vide') } }
    if (-not $a.EndsWith($Ctx.Route, [System.StringComparison]::Ordinal)) { $a = $a + $Ctx.Route }
    return @{ Ok = $true; Adresse = $a; Motif = '' }
}

function Read-ConfigurationBrute {
    param([string]$Chemin)
    # la configuration lue sans la juger : une table des cles connues, ou $null. Sert a pre-remplir et a garder des valeurs.
    try {
        if ([string]::IsNullOrEmpty($Chemin) -or (-not [System.IO.File]::Exists($Chemin))) { return $null }
        $texte = [System.IO.File]::ReadAllText($Chemin, (New-Object System.Text.UTF8Encoding($false)))
        $c = ConvertFrom-Json -InputObject $texte
        if (($null -eq $c) -or ($c -isnot [System.Management.Automation.PSCustomObject])) { return $null }
        $res = @{}
        foreach ($cle in 'adresse', 'jeton', 'dossier', 'saved_games', 'purge_jours', 'stable_min', 'borne_extinction_s') {
            $p = $c.PSObject.Properties[$cle]
            if ($null -ne $p) { $res[$cle] = $p.Value }
        }
        return $res
    }
    catch { return $null }
}

function Get-Reperes {
    param($Ctx, $Tache)
    # ou sont le script d'envoi, sa configuration et son journal : ceux de la tache si elle existe, sinon ceux du paquet
    $scriptPaquet = [System.IO.Path]::Combine($Ctx.Paquet, 'envoi', 'readyroom_envoi.ps1')
    $r = @{ ScriptPaquet = $scriptPaquet; ScriptTache = $null; ScriptEnvoi = $scriptPaquet; Config = $null; Source = 'paquet'; Journal = $null }
    if (($null -ne $Tache) -and $Tache.Existe) {
        $st = Get-ArgumentTache -Arguments $Tache.Arguments -Nom 'File'
        $r.ScriptTache = $st
        if (-not [string]::IsNullOrEmpty($st)) {
            $r.ScriptEnvoi = $st
            $cfg = Get-ArgumentTache -Arguments $Tache.Arguments -Nom 'Config'
            if ([string]::IsNullOrEmpty($cfg)) { $cfg = [System.IO.Path]::Combine((Get-RepertoireDe $st), 'readyroom_envoi.json') }
            $r.Config = $cfg
            $r.Source = 'tache'
        }
    }
    if ($null -eq $r.Config) { $r.Config = [System.IO.Path]::Combine($Ctx.Paquet, 'envoi', 'readyroom_envoi.json') }
    $r.Journal = [System.IO.Path]::Combine((Get-RepertoireDe $r.ScriptEnvoi), 'readyroom_envoi.log')
    return $r
}

# ------------------------------------------------------------------ la detection : les instances DCS
function Get-DossierSavedGames {
    param($Ctx)
    # Le dossier « Saved Games » du compte et sa source : { Chemin ; Source = 'registre' | 'profil' }, ou $null (ni profil ni valeur utilisable).
    # 1. la valeur du registre du compte (%USERPROFILE%, sans tenir compte de la casse, remplace par le profil DU COMPTE, puis les
    #    autres variables developpees) si le dossier qui en resulte existe ; 2. sinon <profil du compte>\Saved Games.
    $profil = Get-ProfilDuCompte -Compte $Ctx.Compte
    $brut = Get-SavedGamesRegistre -Compte $Ctx.Compte
    if (-not [string]::IsNullOrWhiteSpace($brut)) {
        $v = ([string]$brut).Trim()
        $utilisable = $true
        if ($v -match '(?i)%USERPROFILE%') {
            if ([string]::IsNullOrEmpty($profil)) { $utilisable = $false }
            else { $v = [regex]::Replace($v, '%USERPROFILE%', $profil.Replace('$', '$$'), [System.Text.RegularExpressions.RegexOptions]::IgnoreCase) }
        }
        if ($utilisable) {
            try {
                $v = [System.Environment]::ExpandEnvironmentVariables($v)
                $v = $v.Replace('\', [string][System.IO.Path]::DirectorySeparatorChar)
                if ([System.IO.Directory]::Exists($v)) { return [pscustomobject]@{ Chemin = $v; Source = 'registre' } }
            }
            catch { }
        }
    }
    if ([string]::IsNullOrEmpty($profil)) { return $null }
    return [pscustomobject]@{ Chemin = [System.IO.Path]::Combine($profil, 'Saved Games'); Source = 'profil' }
}

function Get-MotsSavedGames {
    param($Ctx)
    # (dossier, source) tels que les textes les disent ; sans dossier : « introuvable » / « not found » et « - »
    $sg = Get-DossierSavedGames -Ctx $Ctx
    $fr = ($Ctx.Langue -eq 'fr')
    if ($null -eq $sg) { return @($(if ($fr) { 'introuvable' } else { 'not found' }), '-') }
    $src = $sg.Source
    if (-not $fr) { $src = $(if ($sg.Source -eq 'registre') { 'registry' } else { 'profile' }) }
    return @([string]$sg.Chemin, [string]$src)
}

function Get-InstancesDcs {
    param($Ctx)
    # les dossiers « DCS* » du dossier Saved Games du compte (voir Get-DossierSavedGames) qui contiennent Config\ ou Logs\ ; le dcs.log le plus recent en tete
    $dossier = Get-DossierSavedGames -Ctx $Ctx
    if ($null -eq $dossier) { return }
    $sg = $dossier.Chemin
    if (-not [System.IO.Directory]::Exists($sg)) { return }
    $liste = New-Object System.Collections.ArrayList
    foreach ($d in (New-Object System.IO.DirectoryInfo($sg)).GetDirectories()) {
        if (-not $d.Name.StartsWith('DCS', [System.StringComparison]::OrdinalIgnoreCase)) { continue }
        $cfg = [System.IO.Directory]::Exists([System.IO.Path]::Combine($d.FullName, 'Config'))
        $logs = [System.IO.Directory]::Exists([System.IO.Path]::Combine($d.FullName, 'Logs'))
        if (-not ($cfg -or $logs)) { continue }
        $dernier = [DateTime]::MinValue
        $log = [System.IO.Path]::Combine($d.FullName, 'Logs', 'dcs.log')
        if ([System.IO.File]::Exists($log)) { $dernier = (New-Object System.IO.FileInfo($log)).LastWriteTimeUtc }
        $null = $liste.Add([pscustomobject]@{ Nom = $d.Name; Chemin = $d.FullName; DernierLog = $dernier })
    }
    $tries = @($liste | Sort-Object -Property @{ Expression = 'DernierLog'; Descending = $true }, 'Nom')
    foreach ($i in $tries) { $i }
}

function Get-DossierEnregistrements {
    param($Instance)
    return [System.IO.Path]::Combine($Instance.Chemin, 'Logs', 'ReadyRoom')
}

function Get-DossiersRelevesEnvoi {
    param($Cfg)
    # Les dossiers que l'envoi releve (meme regle que readyroom_envoi.ps1) : "dossier", puis le Logs\ReadyRoom de chaque sous-dossier
    # direct de la racine Saved Games (la cle saved_games, sinon le parent de <instance>\Logs\ReadyRoom), sans lien ni jonction, 32 au plus.
    # Rend des { Nom ; Dossier }.
    $res = New-Object System.Collections.ArrayList
    $d = $Cfg.Dossier.TrimEnd('\', '/')
    $nom = $d
    $m = [regex]::Match($d, '[\\/]([^\\/]+)[\\/]Logs[\\/]ReadyRoom$', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    if ($m.Success) { $nom = $m.Groups[1].Value }
    else {
        $i = $d.LastIndexOfAny([char[]]@('\', '/'))
        if ($i -ge 0) { $nom = $d.Substring($i + 1) }
    }
    $null = $res.Add([pscustomobject]@{ Nom = $nom; Dossier = $Cfg.Dossier })
    $racine = ''
    if ($Cfg.SavedGames.Length -gt 0) { $racine = $Cfg.SavedGames }
    else {
        $m2 = [regex]::Match($d, '^(?<racine>.+)[\\/][^\\/]+[\\/]Logs[\\/]ReadyRoom$', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
        if ($m2.Success) { $racine = $m2.Groups['racine'].Value }
    }
    if ($racine.Length -eq 0) { return @($res) }
    $noms = New-Object System.Collections.ArrayList
    try {
        foreach ($sd in (New-Object System.IO.DirectoryInfo($racine)).GetDirectories()) {
            if (($sd.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
            $logs = New-Object System.IO.DirectoryInfo([System.IO.Path]::Combine($sd.FullName, 'Logs'))
            if ((-not $logs.Exists) -or (($logs.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)) { continue }
            $rr = New-Object System.IO.DirectoryInfo([System.IO.Path]::Combine($logs.FullName, 'ReadyRoom'))
            if ((-not $rr.Exists) -or (($rr.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)) { continue }
            $null = $noms.Add($sd.Name)
        }
    }
    catch { return @($res) }
    $tries = @($noms | Sort-Object { $_.ToLowerInvariant() }, { $_ })
    if ($tries.Count -gt 32) { $tries = @($tries[0..31]) }
    foreach ($n in $tries) {
        $dossier = [System.IO.Path]::Combine($racine, $n, 'Logs', 'ReadyRoom')
        $deja = $false
        foreach ($x in $res) { if (Test-MemeChemin $x.Dossier $dossier) { $deja = $true } }
        if (-not $deja) { $null = $res.Add([pscustomobject]@{ Nom = $n; Dossier = $dossier }) }
    }
    return @($res)
}

function Get-InstancesPourAgent {
    param($Ctx, $Instance)
    # Les instances ou « dans toutes les instances » pose l'agent : celles de la racine qui ont un dossier Scripts\Hooks ou un
    # dossier Config (un dossier DCS* qui n'a que des Logs n'est pas une instance configuree), l'instance choisie en tete.
    $res = New-Object System.Collections.ArrayList
    $null = $res.Add($Instance)
    foreach ($i in @(Get-InstancesDcs -Ctx $Ctx)) {
        if (Test-MemeChemin $i.Chemin $Instance.Chemin) { continue }
        $hooks = [System.IO.Directory]::Exists([System.IO.Path]::Combine($i.Chemin, 'Scripts', 'Hooks'))
        $cfg = [System.IO.Directory]::Exists([System.IO.Path]::Combine($i.Chemin, 'Config'))
        if ($hooks -or $cfg) { $null = $res.Add($i) }
    }
    return @($res)
}

function Get-VersionEnCours {
    param($Instance, [DateTime]$DebutDcsUtc)
    # La version de l'agent qui tourne, si on peut la savoir : la 4e colonne de la ligne H du dernier enregistrement de l'instance,
    # a condition qu'il ait ete ouvert apres le demarrage de DCS. Sinon $null.
    try {
        $dossier = Get-DossierEnregistrements -Instance $Instance
        if (-not [System.IO.Directory]::Exists($dossier)) { return $null }
        $dernier = $null
        foreach ($f in (New-Object System.IO.DirectoryInfo($dossier)).GetFiles('*.rrlog')) {
            if (($null -eq $dernier) -or ($f.CreationTimeUtc -gt $dernier.CreationTimeUtc)) { $dernier = $f }
        }
        if (($null -eq $dernier) -or ($dernier.CreationTimeUtc -lt $DebutDcsUtc)) { return $null }
        $fs = New-Object System.IO.FileStream($dernier.FullName, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete))
        try {
            $n = [int][Math]::Min($fs.Length, 2048)
            $tampon = New-Object byte[] $n
            $lu = $fs.Read($tampon, 0, $n)
            $ligne = ([System.Text.Encoding]::GetEncoding(28591).GetString($tampon, 0, $lu) -split "`n")[0].TrimEnd("`r")
        }
        finally { $fs.Dispose() }
        $c = $ligne -split "`t"
        if (($c.Count -ge 4) -and ($c[0] -eq 'H') -and ($c[1] -eq 'rrlog')) { return $c[3] }
    }
    catch { }
    return $null
}

function Get-CheminHook {
    param($Instance)
    return [System.IO.Path]::Combine($Instance.Chemin, 'Scripts', 'Hooks', 'readyroom_agent.lua')
}

function Get-VersionHook {
    param([string]$Chemin)
    $t = Read-TexteLatin1 -Chemin $Chemin
    if ($null -eq $t) { return $null }
    $m = [regex]::Match($t, '(?m)^local RR_VERSION = "([^"]+)"')
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}

function Get-ModeHook {
    param([string]$Chemin)
    $t = Read-TexteLatin1 -Chemin $Chemin
    if ($null -eq $t) { return $null }
    $m = [regex]::Match($t, '(?m)^\s*MODE\s*=\s*"([A-Za-z]+)"')
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}

function Get-CheminNoyau {
    param($Instance)
    return [System.IO.Path]::Combine($Instance.Chemin, 'Scripts', 'ReadyRoom', 'readyroom_agent_noyau.lua')
}

function Get-CheminReglages {
    param($Instance)
    return [System.IO.Path]::Combine($Instance.Chemin, 'Scripts', 'ReadyRoom', 'readyroom_agent_reglages.lua')
}

function Get-VersionChargeur {
    param([string]$Chemin)
    $t = Read-TexteLatin1 -Chemin $Chemin
    if ($null -eq $t) { return $null }
    $m = [regex]::Match($t, '(?m)^local RR_CHARGEUR = "([^"]+)"')
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}

function Get-AgentInstance {
    param($Instance)
    # L'agent d'une instance : le fichier de Scripts\Hooks (le chargeur de la 1.1.0, ou l'agent monolithique 1.0.0), le noyau et les
    # reglages de Scripts\ReadyRoom. Version = celle du noyau (chargeur) ou celle du fichier (monolithique) ; mode = celui des reglages
    # (chargeur ; absent = complet) ou celui du fichier (monolithique).
    $hook = Get-CheminHook -Instance $Instance
    $noyau = Get-CheminNoyau -Instance $Instance
    $reglages = Get-CheminReglages -Instance $Instance
    $existe = [System.IO.File]::Exists($hook)
    $noyauExiste = [System.IO.File]::Exists($noyau)
    $reglagesExiste = [System.IO.File]::Exists($reglages)
    $chargeur = $null
    $version = $null
    $mode = $null
    if ($existe) {
        $chargeur = Get-VersionChargeur -Chemin $hook
        if ($null -eq $chargeur) {
            $version = Get-VersionHook -Chemin $hook
            $mode = Get-ModeHook -Chemin $hook
        }
        else {
            if ($noyauExiste) { $version = Get-VersionHook -Chemin $noyau }
            if ($reglagesExiste) { $mode = Get-ModeHook -Chemin $reglages }
            if ($null -eq $mode) { $mode = 'complet' }
        }
    }
    return [pscustomobject]@{
        Hook = $hook; Existe = $existe; Chargeur = $chargeur; Noyau = $noyau; NoyauExiste = $noyauExiste
        Reglages = $reglages; ReglagesExiste = $reglagesExiste; Version = $version; Mode = $mode
    }
}

function Write-OctetsAtomique {
    param([string]$Chemin, [byte[]]$Octets)
    # ecrit a cote puis remplace : un lecteur (DCS qui relit le noyau) ne voit jamais un fichier a moitie ecrit
    $tmp = $Chemin + '.tmp'
    try {
        [System.IO.File]::WriteAllBytes($tmp, $Octets)
        if ([System.IO.File]::Exists($Chemin)) { [System.IO.File]::Replace($tmp, $Chemin, [NullString]::Value) }
        else { [System.IO.File]::Move($tmp, $Chemin) }
    }
    catch {
        try { if ([System.IO.File]::Exists($tmp)) { [System.IO.File]::Delete($tmp) } } catch { }
        throw
    }
}

function Get-ReglagesDepuisHook {
    param([string]$Chemin)
    # le bloc RR_CONFIG = { ... } d'un agent monolithique 1.0.0 : { cle = texte de la valeur }
    $res = [ordered]@{}
    $t = Read-TexteLatin1 -Chemin $Chemin
    if ($null -eq $t) { return $res }
    $i = $t.IndexOf('RR_CONFIG = {')
    if ($i -lt 0) { return $res }
    $j = $t.IndexOf("`n}", $i)
    if ($j -lt 0) { return $res }
    foreach ($m in [regex]::Matches($t.Substring($i, $j - $i), '(?m)^[ \t]*([A-Z][A-Z_]*)[ \t]*=[ \t]*("[^"]*"|-?[0-9][0-9.eE+-]*)[ \t]*,')) {
        $res[$m.Groups[1].Value] = $m.Groups[2].Value
    }
    return $res
}

function New-TexteReglages {
    param([byte[]]$Modele, $Anciens)
    # le fichier de reglages du paquet, dont les valeurs sont remplacees par celles de l'ancien agent (cle par cle, seulement
    # si elles different) ; rend les octets et la liste des cles reprises
    $latin1 = [System.Text.Encoding]::GetEncoding(28591)
    $texte = $latin1.GetString($Modele)
    $reprises = New-Object System.Collections.ArrayList
    if ($null -ne $Anciens) {
        foreach ($cle in @($Anciens.Keys)) {
            $re = New-Object System.Text.RegularExpressions.Regex('(?m)^([ \t]*' + [regex]::Escape([string]$cle) + '[ \t]*=[ \t]*)("[^"]*"|-?[0-9][0-9.eE+-]*)([ \t]*,)')
            $m = $re.Match($texte)
            if ((-not $m.Success) -or ($m.Groups[2].Value -eq [string]$Anciens[$cle])) { continue }
            $texte = $texte.Substring(0, $m.Index) + $m.Groups[1].Value + [string]$Anciens[$cle] + $m.Groups[3].Value + $texte.Substring($m.Index + $m.Length)
            $null = $reprises.Add([string]$cle)
        }
    }
    return [pscustomobject]@{ Octets = $latin1.GetBytes($texte); Reprises = @($reprises) }
}

function Compare-Versions {
    param([string]$A, [string]$B)
    $va = $null
    $vb = $null
    if ([version]::TryParse($A, [ref]$va) -and [version]::TryParse($B, [ref]$vb)) { return $va.CompareTo($vb) }
    if ($A -eq $B) { return 0 }
    return $null
}

# ------------------------------------------------------------------ les six etats
function Get-EtatAgent {
    param($Ctx, $Instance)
    if ($null -eq $Instance) { return (New-Etat 'agent' 'gris' (Get-Texte $Ctx 'ag_sans_instance') (Get-Texte $Ctx 'sans_instance') @()) }
    $ag = Get-AgentInstance -Instance $Instance
    $hook = $ag.Hook
    if (-not $ag.Existe) {
        return (New-Etat 'agent' 'rouge' (Get-Texte $Ctx 'ag_absent') (Get-Texte $Ctx 'ag_absent_detail' @([System.IO.Path]::GetDirectoryName($hook))) @())
    }
    $noyauPaquet = [System.IO.Path]::Combine($Ctx.Paquet, 'readyroom_agent_noyau.lua')
    $v = $ag.Version
    $mode = $ag.Mode
    $pv = $null
    if ([System.IO.File]::Exists($noyauPaquet)) { $pv = Get-VersionHook -Chemin $noyauPaquet }
    $pose = Get-HeurePoseFichier -Chemin $hook
    $procs = @(Get-ProcessusDcs)
    $items = @()
    $autreAncienne = $false
    if (($null -ne $ag.Chargeur) -and (-not $ag.NoyauExiste)) { $items += (New-Item2 'orange' (Get-Texte $Ctx 'ag_noyau_absent') (Get-Texte $Ctx 'ag_noyau_absent_detail' @([System.IO.Path]::GetDirectoryName($ag.Noyau)))) }
    elseif ($null -eq $v) { $items += (New-Item2 'orange' (Get-Texte $Ctx 'ag_illisible') (Get-Texte $Ctx 'ag_illisible_detail')) }
    elseif ($null -ne $pv) {
        $c = Compare-Versions -A $v -B $pv
        if ($null -eq $c) { if ($v -ne $pv) { $c = -1 } else { $c = 0 } }
        if ($c -lt 0) { $items += (New-Item2 'orange' (Get-Texte $Ctx 'ag_ancienne') (Get-Texte $Ctx 'ag_versions' @($v, $pv))) }
        elseif ($c -gt 0) { $items += (New-Item2 'orange' (Get-Texte $Ctx 'ag_recente') (Get-Texte $Ctx 'ag_versions' @($v, $pv))) }
    }
    if ($mode -eq 'eteint') { $items += (New-Item2 'orange' (Get-Texte $Ctx 'ag_eteint') (Get-Texte $Ctx 'ag_eteint_detail')) }
    elseif (($mode -ne 'complet') -and ($mode -ne 'evenements')) { $items += (New-Item2 'orange' (Get-Texte $Ctx 'ag_mode_illisible') (Get-Texte $Ctx 'ag_mode_illisible_detail')) }
    $avant = $false
    foreach ($p in $procs) { if (($null -ne $p.DebutUtc) -and ($p.DebutUtc -lt $pose)) { $avant = $true } }
    if ($avant) { $items += (New-Item2 'orange' (Get-Texte $Ctx 'ag_redemarrer') (Get-Texte $Ctx 'ag_redemarrer_detail')) }

    $vTxt = $v
    if ($null -eq $vTxt) { $vTxt = '?' }
    $mTxt = $mode
    if ($null -eq $mTxt) { $mTxt = '?' }
    $faits = @((Get-Texte $Ctx 'fait_fichier' @($hook)), (Get-Texte $Ctx 'fait_version_mode' @($vTxt, $mTxt)))
    if ($null -ne $pv) { $faits += (Get-Texte $Ctx 'fait_version_paquet' @($pv)) }
    if ($null -ne $ag.Chargeur) {
        $faits += (Get-Texte $Ctx 'fait_chargeur' @($ag.Chargeur, $vTxt))
        if ($ag.ReglagesExiste) { $faits += (Get-Texte $Ctx 'fait_reglages' @($ag.Reglages)) }
        else { $faits += (Get-Texte $Ctx 'fait_reglages_defaut' @($ag.Reglages)) }
    }
    # la version qui tourne, si le dernier enregistrement (ouvert apres le demarrage de DCS) la dit et qu'elle n'est pas la version posee
    $debuts = @($procs | Where-Object { $null -ne $_.DebutUtc } | ForEach-Object { $_.DebutUtc } | Sort-Object)
    if (($debuts.Count -gt 0) -and ($null -ne $v)) {
        $vc = Get-VersionEnCours -Instance $Instance -DebutDcsUtc $debuts[0]
        if (($null -ne $vc) -and ($vc -ne $v)) { $faits += (Get-Texte $Ctx 'fait_version_en_cours' @($v, $vc)) }
    }
    # plusieurs instances : combien ont l'agent, en quelle version, lesquelles ne sont pas a la version du paquet
    $toutes = @(Get-InstancesDcs -Ctx $Ctx)
    if ($toutes.Count -gt 1) {
        $avec = @()
        $anciennes = @()
        foreach ($i in $toutes) {
            $agi = Get-AgentInstance -Instance $i
            if (-not $agi.Existe) { continue }
            $vi = $agi.Version
            $vTxtI = $vi
            if ($null -eq $vTxtI) { $vTxtI = '?' }
            $avec += ($i.Nom + ' ' + $vTxtI)
            if (($null -ne $pv) -and ($vi -ne $pv)) {
                $anciennes += ($i.Nom + ' ' + $vTxtI)
                if (-not (Test-MemeChemin $i.Chemin $Instance.Chemin)) { $autreAncienne = $true }
            }
        }
        $faits += (Get-Texte $Ctx 'fait_instances_agent' @([string]$avec.Count, [string]$toutes.Count, ($avec -join ', ')))
        if ($anciennes.Count -gt 0) { $faits += (Get-Texte $Ctx 'fait_instances_pas_a_jour' @($pv, ($anciennes -join ', '))) }
    }
    if ($procs.Count -eq 0) { $faits += (Get-Texte $Ctx 'fait_dcs_arret') }
    foreach ($p in $procs) {
        $cpt = $p.Compte
        if ([string]::IsNullOrEmpty($cpt)) { $cpt = '?' }
        $depuis = '?'
        if ($null -ne $p.DebutUtc) { $depuis = Format-DateLocale $p.DebutUtc }
        $faits += (Get-Texte $Ctx 'fait_dcs' @($p.Nom, $cpt, $depuis))
    }
    if ($autreAncienne) { $items += (New-Item2 'orange' (Get-Texte $Ctx 'ag_autres_anciennes') (Get-Texte $Ctx 'ag_autres_anciennes_detail' @($pv))) }
    if ($items.Count -eq 0) { return (New-Etat 'agent' 'vert' (Get-Texte $Ctx 'ag_ok') (Get-Texte $Ctx 'fait_version_mode' @($vTxt, $mTxt)) $faits) }
    $p = Get-Pire -Items $items
    return (New-Etat 'agent' $p.Couleur $p.Titre $p.Detail $faits)
}

function Get-EtatEnvoi {
    param($Ctx, $Tache, $Reperes)
    $cfg = $null
    $motif = $null
    try { $cfg = Get-ConfigurationEnvoi -Chemin $Reperes.Config }
    catch { $motif = [string]$_.Exception.Message }
    $faits = @((Get-Texte $Ctx 'fait_config' @($Reperes.Config)))
    $items = @()
    if ($null -ne $cfg) {
        $faits += (Get-Texte $Ctx 'fait_adresse' @($cfg.Adresse))
        $faits += (Get-Texte $Ctx 'fait_dossier' @($cfg.Dossier))
        $faits += (Get-Texte $Ctx 'fait_jeton_present')
    }
    else {
        if ($motif -eq 'configuration refusee : fichier absent') { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'ev_absente') (ConvertTo-MotifLisible $Ctx $motif)) }
        else { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'ev_refusee') (ConvertTo-MotifLisible $Ctx $motif)) }
    }
    if (($Reperes.Source -eq 'tache') -and (-not (Test-MemeChemin $Reperes.ScriptTache $Reperes.ScriptPaquet))) {
        $items += (New-Item2 'orange' (Get-Texte $Ctx 'ev_autre') (Get-Texte $Ctx 'script_autre' @($Reperes.ScriptTache)))
    }
    if ($items.Count -eq 0) { return (New-Etat 'envoi' 'vert' (Get-Texte $Ctx 'ev_ok') (Get-Texte $Ctx 'ev_ok_detail' @($cfg.Adresse)) $faits) }
    $p = Get-Pire -Items $items
    return (New-Etat 'envoi' $p.Couleur $p.Titre $p.Detail $faits)
}

function Get-EtatTache {
    param($Ctx, $Tache, $Reperes)
    if (-not $Tache.Lisible) { return (New-Etat 'tache' 'gris' (Get-Texte $Ctx 'tache_illisible') (Get-Texte $Ctx 'illisible_droits') @()) }
    if (-not $Tache.Existe) { return (New-Etat 'tache' 'rouge' (Get-Texte $Ctx 'tache_absente') (Get-Texte $Ctx 'tache_absente_detail' @($Ctx.NomTache)) @()) }
    $items = @()
    if ($Tache.Etat -eq 'Disabled') { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'tache_desactivee') (Get-Texte $Ctx 'tache_desactivee_detail')) }
    if (-not (Test-MemeCompte $Tache.Compte $Ctx.Compte)) { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'tache_compte') (Get-Texte $Ctx 'tache_compte_detail' @($Tache.Compte, $Ctx.Compte))) }
    if ($Tache.Connexion -ne 'S4U') { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'tache_s4u') (Get-Texte $Ctx 'tache_s4u_detail')) }
    $st = $Reperes.ScriptTache
    if ([string]::IsNullOrEmpty($st) -or (-not [System.IO.File]::Exists($st))) {
        $nom = $st
        if ([string]::IsNullOrEmpty($nom)) { $nom = '?' }
        $items += (New-Item2 'rouge' (Get-Texte $Ctx 'tache_script') (Get-Texte $Ctx 'tache_script_detail' @($nom)))
    }
    elseif (-not (Test-MemeChemin $st $Reperes.ScriptPaquet)) {
        $items += (New-Item2 'orange' (Get-Texte $Ctx 'tache_autre') (Get-Texte $Ctx 'script_autre' @($st)))
    }
    $r = $Tache.DernierResultat
    if ($null -ne $r) {
        if ($r -eq 267011) { $items += (New-Item2 'orange' (Get-Texte $Ctx 'tache_jamais') (Get-Texte $Ctx 'tache_jamais_detail')) }
        elseif ($r -eq 267009) { $items += (New-Item2 'orange' (Get-Texte $Ctx 'tache_en_cours') (Get-Texte $Ctx 'tache_en_cours_detail')) }
        elseif ($r -ne 0) { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'tache_echec') (Get-Texte $Ctx 'tache_echec_detail' @([string]$r, ('0x' + ([int64]$r).ToString('X8'))))) }
    }
    $rTxt = '-'
    if ($null -ne $r) { $rTxt = [string]$r }
    $faits = @((Get-Texte $Ctx 'fait_paquet' @($Ctx.Paquet)), (Get-Texte $Ctx 'fait_compte_tache' @($Tache.Compte, $Tache.Connexion)),
        (Get-Texte $Ctx 'fait_lancement' @((Format-DateLocale $Tache.DernierLancementUtc), $rTxt, (Format-DateLocale $Tache.ProchainLancementUtc))))
    if ($items.Count -eq 0) {
        return (New-Etat 'tache' 'vert' (Get-Texte $Ctx 'tache_ok') (Get-Texte $Ctx 'tache_ok_detail' @($Tache.Compte, (Format-DateLocale $Tache.DernierLancementUtc), (Format-DateLocale $Tache.ProchainLancementUtc))) $faits)
    }
    $p = Get-Pire -Items $items
    return (New-Etat 'tache' $p.Couleur $p.Titre $p.Detail $faits)
}

function Get-EtatReadyRoom {
    param($Ctx)
    $s = $Ctx.Sonde
    if ($null -eq $s) { return (New-Etat 'rr' 'gris' (Get-Texte $Ctx 'rr_pas_teste') (Get-Texte $Ctx 'rr_pas_teste_detail') @()) }
    $faits = @((Get-Texte $Ctx 'fait_sonde_heure' @((Format-DateLocale $s.Heure))))
    if ($s.Hote.Length -gt 0) { $faits += (Get-Texte $Ctx 'fait_hote' @($s.Hote, [string]$s.Port)) }
    if ($null -ne $s.ExpireUtc) { $faits += (Get-Texte $Ctx 'fait_certificat' @($s.Emetteur, $s.ExpireUtc.ToString('yyyy-MM-dd'))) }
    foreach ($e in @($s.Etapes)) { $faits += $e.Texte }
    $items = @()
    switch ($s.Verdict) {
        'nom' { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'rr_nom') (Get-Texte $Ctx 'rr_nom_detail' @($s.Hote))) }
        'connexion' { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'rr_connexion') (Get-Texte $Ctx 'rr_connexion_detail' @($s.Hote, [string]$s.Port))) }
        'certificat' { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'rr_certificat') $s.Resume) }
        'jeton_refuse' { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'rr_jeton_refuse') (Get-Texte $Ctx 'rr_jeton_refuse_detail')) }
        'panne' { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'rr_panne') (Get-Texte $Ctx 'rr_panne_detail')) }
        'route_absente' { $items += (New-Item2 'orange' (Get-Texte $Ctx 'rr_route') (Get-Texte $Ctx 'rr_route_detail')) }
        'autre_code' { $items += (New-Item2 'orange' (Get-Texte $Ctx 'rr_autre') (Get-Texte $Ctx 'rr_autre_detail' @([string]$s.Code))) }
    }
    if (($null -ne $s.ExpireUtc) -and (($s.ExpireUtc - [DateTime]::UtcNow).TotalDays -lt 14) -and ($s.Verdict -ne 'certificat') -and ($s.Verdict -ne 'nom') -and ($s.Verdict -ne 'connexion')) {
        $items += (New-Item2 'orange' (Get-Texte $Ctx 'rr_expire') (Get-Texte $Ctx 'rr_expire_detail' @($s.Hote, $s.ExpireUtc.ToString('yyyy-MM-dd'))))
    }
    if ($items.Count -eq 0) { return (New-Etat 'rr' 'vert' (Get-Texte $Ctx 'rr_ok') (Get-Texte $Ctx 'rr_ok_detail') $faits) }
    $p = Get-Pire -Items $items
    return (New-Etat 'rr' $p.Couleur $p.Titre $p.Detail $faits)
}

function Get-StatsDossier {
    param([string]$Dossier)
    # les marqueurs et les .rrlog d'un dossier : comptes, liste des .rrlog, ceux qui n'ont pas de marqueur
    $fichiers = @()
    if ([System.IO.Directory]::Exists($Dossier)) {
        try { $fichiers = @((New-Object System.IO.DirectoryInfo($Dossier)).GetFiles()) }
        catch { $fichiers = @() }
    }
    $noms = @{}
    foreach ($f in $fichiers) { $noms[$f.Name.ToLowerInvariant()] = $true }
    $st = @{ envoye = 0; sansjoueur = 0; refuse = 0; rrlogs = @(); attente = @() }
    foreach ($f in $fichiers) {
        $nm = $f.Name.ToLowerInvariant()
        if ($nm.EndsWith('.rrlog.envoye')) { $st.envoye++ }
        elseif ($nm.EndsWith('.rrlog.sansjoueur')) { $st.sansjoueur++ }
        elseif ($nm.EndsWith('.rrlog.refuse')) { $st.refuse++ }
        elseif ($nm.EndsWith('.rrlog')) {
            $st.rrlogs += $f
            if (-not ($noms.ContainsKey($nm + '.envoye') -or $noms.ContainsKey($nm + '.sansjoueur') -or $noms.ContainsKey($nm + '.refuse'))) { $st.attente += $f }
        }
    }
    return $st
}

function Get-EtatEnvois {
    param($Ctx, $Instance, $Reperes)
    if ($null -eq $Instance) { return (New-Etat 'envois' 'gris' (Get-Texte $Ctx 'envois_sans_instance') (Get-Texte $Ctx 'sans_instance') @()) }
    $dossier = Get-DossierEnregistrements -Instance $Instance
    # les dossiers que l'envoi releve : celui de l'instance choisie ; avec une configuration valide, ceux des autres instances aussi
    $releves = @([pscustomobject]@{ Nom = $Instance.Nom; Dossier = $dossier })
    try {
        $cfgE = Get-ConfigurationEnvoi -Chemin $Reperes.Config
        foreach ($x in @(Get-DossiersRelevesEnvoi -Cfg $cfgE)) {
            $deja = $false
            foreach ($y in $releves) { if (Test-MemeChemin $y.Dossier $x.Dossier) { $deja = $true } }
            if (-not $deja) { $releves += $x }
        }
    }
    catch { }
    $n = @{ envoye = 0; sansjoueur = 0; refuse = 0 }
    $rrlogs = @()
    $attente = @()
    $parInstance = @()
    foreach ($r in $releves) {
        $st = Get-StatsDossier -Dossier $r.Dossier
        $n.envoye += $st.envoye
        $n.sansjoueur += $st.sansjoueur
        $n.refuse += $st.refuse
        $rrlogs += $st.rrlogs
        $attente += $st.attente
        $parInstance += (Get-Texte $Ctx 'fait_comptes_instance' @($r.Nom, [string]$st.envoye, [string]$st.sansjoueur, [string]$st.refuse, [string]@($st.attente).Count))
    }
    $maintenant = [DateTime]::UtcNow
    $vieux = @($attente | Where-Object { ($maintenant - $_.LastWriteTimeUtc).TotalHours -gt 1 } | Sort-Object -Property LastWriteTimeUtc)

    # le journal de l'envoi : la derniere issue d'envoi, la derniere ligne
    $der401 = $false
    $derniereLigne = $null
    $jl = Get-FinDeFichier -Chemin $Reperes.Journal -Octets 65536
    if ($null -ne $jl) {
        if ($jl.Count -gt 0) { $derniereLigne = [string]$jl[$jl.Count - 1] }
        for ($i = $jl.Count - 1; $i -ge 0; $i--) {
            $champs = ([string]$jl[$i]) -split "`t"
            $txt = ''
            if ($champs.Count -ge 4) { $txt = $champs[3] }
            if ($txt -match '^(envoye|refuse|jeton refuse|echec|erreur)') {
                if ($txt -match '^jeton refuse 401') { $der401 = $true }
                break
            }
        }
    }
    # la derniere ligne [READYROOM] de dcs.log
    $ligneDcs = $null
    $dl = Get-FinDeFichier -Chemin ([System.IO.Path]::Combine($Instance.Chemin, 'Logs', 'dcs.log')) -Octets 524288
    if ($null -ne $dl) {
        for ($i = $dl.Count - 1; $i -ge 0; $i--) {
            if (([string]$dl[$i]).IndexOf('[READYROOM]') -ge 0) { $ligneDcs = [string]$dl[$i]; break }
        }
    }

    $faits = @()
    if ($rrlogs.Count -gt 0) {
        $dernier = @($rrlogs | Sort-Object -Property LastWriteTimeUtc)[$rrlogs.Count - 1]
        $faits += (Get-Texte $Ctx 'fait_dernier_rrlog' @($dernier.Name, (Format-Age $Ctx ($maintenant - $dernier.LastWriteTimeUtc))))
    }
    $faits += (Get-Texte $Ctx 'fait_comptes' @([string]$n.envoye, [string]$n.sansjoueur, [string]$n.refuse, [string]$attente.Count))
    if ($releves.Count -gt 1) { foreach ($l in $parInstance) { $faits += $l } }
    if ($null -ne $ligneDcs) { $faits += (Get-Texte $Ctx 'fait_ligne_dcs' @($ligneDcs)) } else { $faits += (Get-Texte $Ctx 'fait_ligne_dcs_aucune') }
    if ($null -ne $derniereLigne) { $faits += (Get-Texte $Ctx 'fait_journal' @($derniereLigne)) } else { $faits += (Get-Texte $Ctx 'fait_journal_aucun') }

    $items = @()
    if ($der401) { $items += (New-Item2 'rouge' (Get-Texte $Ctx 'envois_401') (Get-Texte $Ctx 'envois_401_detail')) }
    if ($rrlogs.Count -eq 0) { $items += (New-Item2 'gris' (Get-Texte $Ctx 'envois_aucun') (Get-Texte $Ctx 'envois_aucun_detail' @($dossier))) }
    if ($vieux.Count -gt 0) {
        $d = Get-Texte $Ctx 'envois_attente_detail' @([string]$vieux.Count, $vieux[0].Name)
        if (@(Get-ProcessusDcs).Count -gt 0) { $d = $d + ' ' + (Get-Texte $Ctx 'envois_attente_dcs') }
        $items += (New-Item2 'orange' (Get-Texte $Ctx 'envois_attente') $d)
    }
    if ($items.Count -eq 0) {
        return (New-Etat 'envois' 'vert' (Get-Texte $Ctx 'envois_ok') (Get-Texte $Ctx 'fait_comptes' @([string]$n.envoye, [string]$n.sansjoueur, [string]$n.refuse, [string]$attente.Count)) $faits)
    }
    $p = Get-Pire -Items $items
    return (New-Etat 'envois' $p.Couleur $p.Titre $p.Detail $faits)
}

function Get-EtatExtinction {
    param($Ctx, $Reperes)
    $ini = Get-CheminPsscripts
    if ([string]::IsNullOrEmpty($ini) -or (-not [System.IO.File]::Exists($ini))) {
        return (New-Etat 'extinction' 'gris' (Get-Texte $Ctx 'ext_non_pose') (Get-Texte $Ctx 'ext_non_pose_detail') @())
    }
    $texte = $null
    try { $texte = [System.IO.File]::ReadAllText($ini) }
    catch { return (New-Etat 'extinction' 'gris' (Get-Texte $Ctx 'ext_illisible') (Get-Texte $Ctx 'illisible_droits') @()) }
    $section = ''
    $cibles = @()
    foreach ($l in @($texte -split "`n")) {
        $l = $l.Trim().TrimStart([char]0xFEFF)
        if ($l -match '^\[(.+)\]$') { $section = $Matches[1].ToLowerInvariant(); continue }
        if (($section -eq 'shutdown') -and ($l -match '^\d+CmdLine=(.*)$')) {
            $cmd = $Matches[1].Trim().Trim('"')
            if ($cmd -match '(?i)readyroom_envoi\.ps1$') { $cibles += $cmd }
        }
    }
    if ($cibles.Count -eq 0) { return (New-Etat 'extinction' 'gris' (Get-Texte $Ctx 'ext_non_pose') (Get-Texte $Ctx 'ext_non_pose_detail') @()) }
    foreach ($c in $cibles) {
        if (Test-MemeChemin $c $Reperes.ScriptPaquet) { return (New-Etat 'extinction' 'vert' (Get-Texte $Ctx 'ext_ok') (Get-Texte $Ctx 'ext_ok_detail') @((Get-Texte $Ctx 'fait_script' @($c)))) }
    }
    return (New-Etat 'extinction' 'orange' (Get-Texte $Ctx 'ext_autre') (Get-Texte $Ctx 'script_autre' @($cibles[0])) @((Get-Texte $Ctx 'fait_script' @($cibles[0]))))
}

function Get-EtatSecurise {
    param($Ctx, [string]$Cle, [scriptblock]$Bloc)
    # une erreur imprevue dans le calcul d'une ligne ne fait pas tomber la fenetre : la ligne devient grise
    try { return (& $Bloc) }
    catch { return (New-Etat $Cle 'gris' (Get-Texte $Ctx 'etat_illisible') (Get-Texte $Ctx 'etat_illisible_detail' @((Get-ErreurInterne -Ex $_.Exception).GetType().Name)) @()) }
}

function Get-Etats {
    param($Ctx, $Instance)
    # les six lignes, dans l'ordre de la fenetre ; aucun appel reseau
    $tache = Get-TacheEnvoi -Nom $Ctx.NomTache
    $rep = Get-Reperes -Ctx $Ctx -Tache $tache
    Get-EtatSecurise -Ctx $Ctx -Cle 'agent' -Bloc { Get-EtatAgent -Ctx $Ctx -Instance $Instance }
    Get-EtatSecurise -Ctx $Ctx -Cle 'envoi' -Bloc { Get-EtatEnvoi -Ctx $Ctx -Tache $tache -Reperes $rep }
    Get-EtatSecurise -Ctx $Ctx -Cle 'tache' -Bloc { Get-EtatTache -Ctx $Ctx -Tache $tache -Reperes $rep }
    Get-EtatSecurise -Ctx $Ctx -Cle 'rr' -Bloc { Get-EtatReadyRoom -Ctx $Ctx }
    Get-EtatSecurise -Ctx $Ctx -Cle 'envois' -Bloc { Get-EtatEnvois -Ctx $Ctx -Instance $Instance -Reperes $rep }
    Get-EtatSecurise -Ctx $Ctx -Cle 'extinction' -Bloc { Get-EtatExtinction -Ctx $Ctx -Reperes $rep }
}

function Get-Situation {
    param($Ctx)
    # ce que la fenetre montre au-dessus des six lignes : les instances, celle qui est proposee, DCS en marche
    $instances = @(Get-InstancesDcs -Ctx $Ctx)
    $procs = @(Get-ProcessusDcs)
    return [pscustomobject]@{ Instances = $instances; Proposee = $(if ($instances.Count -gt 0) { $instances[0] } else { $null }); Processus = $procs }
}

# ------------------------------------------------------------------ la sonde : tester la liaison (le seul appel reseau de l'assistant)
function Open-Tcp {
    param($Adresses, [int]$Port, [int]$DelaiMs)
    # une connexion TCP vers la premiere adresse qui repond, dans le delai donne en tout ; leve une erreur sinon
    $fin = [DateTime]::UtcNow.AddMilliseconds($DelaiMs)
    $derniere = $null
    foreach ($ip in @($Adresses)) {
        $reste = [int][Math]::Max(1, ($fin - [DateTime]::UtcNow).TotalMilliseconds)
        $tcp = New-Object System.Net.Sockets.TcpClient($ip.AddressFamily)
        try {
            $ar = $tcp.BeginConnect($ip, $Port, $null, $null)
            if ($ar.AsyncWaitHandle.WaitOne($reste, $false)) {
                $tcp.EndConnect($ar)
                return , $tcp
            }
            $derniere = 'delai'
        }
        catch { $derniere = (Get-ErreurInterne -Ex $_.Exception).GetType().Name }
        $tcp.Close()
    }
    throw ('connexion impossible : ' + $derniere)
}

function Test-PoigneeTls {
    param([System.Net.Sockets.TcpClient]$Tcp, $Adresses, [string]$Hote, [int]$Port)
    # Poignee de main TLS sur la connexion ouverte. Rend Ok, Motifs (nom, chaine, date, indisponible, poignee), Emetteur, ExpireUtc, Detail.
    # Le rappel de validation accepte tout et note ce que Windows en pense (le motif du refus) : la connexion ne sert qu'a la sonde,
    # rien n'y est envoye. Le certificat est lu DANS le rappel (il peut etre libere ensuite).
    $info = @{ Appelee = $false; Erreurs = 0; Statuts = @(); Emetteur = ''; Expire = $null }
    $bloc = {
        param($expediteur, $certificat, $chaine, $erreurs)
        $info.Appelee = $true
        $info.Erreurs = [int]$erreurs
        $st = @()
        if ($null -ne $chaine) { foreach ($s in $chaine.ChainStatus) { $st += [string]$s.Status } }
        $info.Statuts = $st
        if ($null -ne $certificat) {
            try {
                $c2 = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($certificat)
                $info.Expire = $c2.NotAfter.ToUniversalTime()
                $cn = [regex]::Match($c2.Issuer, 'CN=([^,]+)')
                if ($cn.Success) { $info.Emetteur = $cn.Groups[1].Value.Trim() } else { $info.Emetteur = [string]$c2.Issuer }
            }
            catch { }
        }
        return $true
    }.GetNewClosure()
    $cb = [System.Net.Security.RemoteCertificateValidationCallback]$bloc
    $proto = [System.Security.Authentication.SslProtocols]::None
    if ($PSVersionTable.PSVersion.Major -le 5) { $proto = [System.Security.Authentication.SslProtocols]::Tls12 }
    $res = [pscustomobject]@{ Ok = $false; Motifs = @(); Emetteur = ''; ExpireUtc = $null; Detail = '' }
    $Tcp.ReceiveTimeout = 10000
    $Tcp.SendTimeout = 10000
    $ssl = $null
    $echec = $null
    try {
        $ssl = New-Object System.Net.Security.SslStream($Tcp.GetStream(), $false, $cb)
        $ssl.AuthenticateAsClient($Hote, $null, $proto, $false)
    }
    catch { $echec = (Get-ErreurInterne -Ex $_.Exception) }
    finally { if ($null -ne $ssl) { $ssl.Dispose() } }
    $Tcp.Close()

    if (($null -ne $echec) -or (-not $info.Appelee)) {
        # le rappel de validation n'a pas pu servir (ou la poignee a echoue) : on refait une poignee avec la validation de Windows,
        # qui dit seulement accepte / refuse (et son message)
        $echec2 = $null
        $tcp2 = $null
        $ssl2 = $null
        try {
            $tcp2 = Open-Tcp -Adresses $Adresses -Port $Port -DelaiMs 10000
            $tcp2.ReceiveTimeout = 10000
            $tcp2.SendTimeout = 10000
            $ssl2 = New-Object System.Net.Security.SslStream($tcp2.GetStream(), $false)
            $ssl2.AuthenticateAsClient($Hote, $null, $proto, $false)
            if ($null -ne $ssl2.RemoteCertificate) {
                $c3 = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($ssl2.RemoteCertificate)
                $info.Expire = $c3.NotAfter.ToUniversalTime()
                $cn3 = [regex]::Match($c3.Issuer, 'CN=([^,]+)')
                if ($cn3.Success) { $info.Emetteur = $cn3.Groups[1].Value.Trim() } else { $info.Emetteur = [string]$c3.Issuer }
            }
        }
        catch { $echec2 = (Get-ErreurInterne -Ex $_.Exception) }
        finally {
            if ($null -ne $ssl2) { $ssl2.Dispose() }
            if ($null -ne $tcp2) { $tcp2.Close() }
        }
        if ($null -ne $echec2) {
            $msg = [string]$echec2.Message
            if ($msg.Length -gt 160) { $msg = $msg.Substring(0, 160) }
            $res.Motifs = @('poignee')
            $res.Detail = $echec2.GetType().Name + ' : ' + $msg
            return $res
        }
        $info.Erreurs = 0
        $info.Statuts = @()
    }

    $motifs = @()
    $e = [int]$info.Erreurs
    if (($e -band 1) -ne 0) { $motifs += 'indisponible' }
    if (($e -band 2) -ne 0) { $motifs += 'nom' }
    if (($e -band 4) -ne 0) {
        $date = $false
        $autre = $false
        foreach ($s in @($info.Statuts)) { if ($s -match 'NotTimeValid|Expired') { $date = $true } else { $autre = $true } }
        if ($date) { $motifs += 'date' }
        if ($autre -or (-not $date)) { $motifs += 'chaine' }
    }
    $res.Emetteur = [string]$info.Emetteur
    $res.ExpireUtc = $info.Expire
    if (($null -ne $res.ExpireUtc) -and ($res.ExpireUtc -lt [DateTime]::UtcNow) -and ($motifs -notcontains 'date')) { $motifs += 'date' }
    $res.Motifs = @($motifs)
    $res.Ok = ($motifs.Count -eq 0)
    return $res
}

function Remove-Jeton {
    param([string]$Texte, [string]$Jeton)
    if ([string]::IsNullOrEmpty($Jeton) -or [string]::IsNullOrEmpty($Texte)) { return $Texte }
    return $Texte.Replace($Jeton, '***')
}

function Invoke-Sonde {
    param($Ctx, [string]$Adresse, [string]$Jeton)
    # Dans l'ordre, en s'arretant au premier echec : le nom, la connexion, le certificat, la route et le jeton.
    # La requete finale est un POST SANS fichier (ni X-RR-Fichier, ni X-RR-Sha256, corps vide) : la Ready Room lit le jeton avant
    # tout ; 422 = jeton accepte (rien n'est enregistre), 401 = refuse, 404 = route absente.
    $etapes = New-Object System.Collections.ArrayList
    $r = [pscustomobject]@{
        Heure = [DateTime]::UtcNow; Adresse = $Adresse; Hote = ''; Port = 0; Verdict = ''; Code = 0
        Emetteur = ''; ExpireUtc = $null; Resume = ''; Etapes = @()
    }
    $u = $null
    if ((-not [System.Uri]::TryCreate($Adresse, [System.UriKind]::Absolute, [ref]$u)) -or (($u.Scheme -ne 'https') -and ($u.Scheme -ne 'http'))) {
        $null = $etapes.Add([pscustomobject]@{ Cle = 'nom'; Etat = 'ko'; Texte = (Get-Texte $Ctx 'sonde_adresse_invalide') })
        $r.Verdict = 'nom'
        $r.Etapes = @($etapes)
        $Ctx.Sonde = $r
        return $r
    }
    $hote = $u.DnsSafeHost
    $port = $u.Port
    $r.Hote = $hote
    $r.Port = $port
    $https = ($u.Scheme -eq 'https')
    if ($PSVersionTable.PSVersion.Major -le 5) { [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12 }

    # 1. le nom
    $adresses = @()
    try {
        $tache = [System.Net.Dns]::GetHostAddressesAsync($hote)
        if ($tache.Wait(10000)) { $adresses = @($tache.Result) }
    }
    catch { $adresses = @() }
    if ($adresses.Count -eq 0) {
        $null = $etapes.Add([pscustomobject]@{ Cle = 'nom'; Etat = 'ko'; Texte = (Get-Texte $Ctx 'sonde_nom_ko' @($hote)) })
        $r.Verdict = 'nom'
        $r.Etapes = @($etapes)
        $Ctx.Sonde = $r
        return $r
    }
    $null = $etapes.Add([pscustomobject]@{ Cle = 'nom'; Etat = 'ok'; Texte = (Get-Texte $Ctx 'sonde_nom_ok' @($hote)) })

    # 2. la connexion
    $tcp = $null
    try { $tcp = Open-Tcp -Adresses $adresses -Port $port -DelaiMs 10000 }
    catch {
        $null = $etapes.Add([pscustomobject]@{ Cle = 'connexion'; Etat = 'ko'; Texte = (Get-Texte $Ctx 'sonde_connexion_ko' @($hote, [string]$port)) })
        $r.Verdict = 'connexion'
        $r.Etapes = @($etapes)
        $Ctx.Sonde = $r
        return $r
    }
    $null = $etapes.Add([pscustomobject]@{ Cle = 'connexion'; Etat = 'ok'; Texte = (Get-Texte $Ctx 'sonde_connexion_ok' @($hote, [string]$port)) })

    # 3. le certificat
    if ($https) {
        $t = Test-PoigneeTls -Tcp $tcp -Adresses $adresses -Hote $hote -Port $port
        $r.Emetteur = $t.Emetteur
        $r.ExpireUtc = $t.ExpireUtc
        if (-not $t.Ok) {
            $mots = @()
            foreach ($m in $t.Motifs) { $mots += (Get-Texte $Ctx ('cert_' + $m)) }
            $motif = $mots -join ' '
            if (($t.Motifs -contains 'poignee') -and ($t.Detail.Length -gt 0)) { $motif = $motif + ' (' + $t.Detail + ')' }
            $r.Resume = Get-Texte $Ctx 'sonde_cert_resume' @($motif)
            $null = $etapes.Add([pscustomobject]@{ Cle = 'certificat'; Etat = 'ko'; Texte = (Get-Texte $Ctx 'sonde_cert_ko' @($motif)) })
            $r.Verdict = 'certificat'
            $r.Etapes = @($etapes)
            $Ctx.Sonde = $r
            return $r
        }
        $exp = '?'
        if ($null -ne $t.ExpireUtc) { $exp = $t.ExpireUtc.ToString('yyyy-MM-dd') }
        $null = $etapes.Add([pscustomobject]@{ Cle = 'certificat'; Etat = 'ok'; Texte = (Get-Texte $Ctx 'sonde_cert_ok' @($t.Emetteur, $exp)) })
    }
    else {
        $tcp.Close()
        $null = $etapes.Add([pscustomobject]@{ Cle = 'certificat'; Etat = 'na'; Texte = (Get-Texte $Ctx 'sonde_cert_na') })
    }

    # 4. la route et le jeton
    Add-Type -AssemblyName System.Net.Http
    $client = $null
    $req = $null
    $code = 0
    $erreur = ''
    try {
        $h = New-Object System.Net.Http.HttpClientHandler
        $h.AllowAutoRedirect = $false
        $client = New-Object System.Net.Http.HttpClient($h)
        $client.Timeout = [TimeSpan]::FromSeconds(15)
        $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Post, $Adresse)
        $null = $req.Headers.TryAddWithoutValidation('Authorization', 'Bearer ' + $Jeton)
        $contenu = [System.Net.Http.ByteArrayContent]::new([byte[]]@())
        $contenu.Headers.ContentType = New-Object System.Net.Http.Headers.MediaTypeHeaderValue('application/gzip')
        $req.Content = $contenu
        $rep = $client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
        try { $code = [int]$rep.StatusCode }
        finally { $rep.Dispose() }
    }
    catch {
        $e = Get-ErreurInterne -Ex $_.Exception
        $m = [string]$e.Message
        if ($m.Length -gt 160) { $m = $m.Substring(0, 160) }
        $erreur = Remove-Jeton -Texte ($e.GetType().Name + ' : ' + $m) -Jeton $Jeton
        $code = 0
    }
    finally {
        if ($null -ne $req) { $req.Dispose() }
        if ($null -ne $client) { $client.Dispose() }
    }
    $r.Code = $code
    if ($code -eq 422) {
        $r.Verdict = 'jeton_accepte'
        $null = $etapes.Add([pscustomobject]@{ Cle = 'jeton'; Etat = 'ok'; Texte = (Get-Texte $Ctx 'sonde_jeton_ok') })
    }
    elseif ($code -eq 401) {
        $r.Verdict = 'jeton_refuse'
        $null = $etapes.Add([pscustomobject]@{ Cle = 'jeton'; Etat = 'ko'; Texte = (Get-Texte $Ctx 'sonde_jeton_refuse') })
    }
    elseif ($code -eq 404) {
        $r.Verdict = 'route_absente'
        $null = $etapes.Add([pscustomobject]@{ Cle = 'jeton'; Etat = 'ko'; Texte = (Get-Texte $Ctx 'sonde_route_absente') })
    }
    elseif ($code -eq 0) {
        $r.Verdict = 'panne'
        $null = $etapes.Add([pscustomobject]@{ Cle = 'jeton'; Etat = 'ko'; Texte = (Get-Texte $Ctx 'sonde_panne' @($erreur)) })
    }
    else {
        $r.Verdict = 'autre_code'
        $null = $etapes.Add([pscustomobject]@{ Cle = 'jeton'; Etat = 'ko'; Texte = (Get-Texte $Ctx 'sonde_autre_code' @([string]$code)) })
    }
    $r.Etapes = @($etapes)
    $Ctx.Sonde = $r
    return $r
}

function Get-LignesSonde {
    param($Ctx, $Sonde)
    $l = @()
    foreach ($e in @($Sonde.Etapes)) { $l += $e.Texte }
    $l += (Get-Texte $Ctx 'sonde_note')
    return $l
}

# ------------------------------------------------------------------ installer ou mettre a jour
function Invoke-ScriptEnvoi {
    param([string]$Script, [hashtable]$Parametres)
    # lance installer_envoi.ps1 dans cette session : rend son code de sortie et ses lignes. Rien d'autre n'atteint le planificateur.
    $global:LASTEXITCODE = 0
    $lignes = @(& $Script @Parametres *>&1 | ForEach-Object { [string]$_ })
    return [pscustomobject]@{ Code = [int]$global:LASTEXITCODE; Lignes = @($lignes) }
}

function New-Resultat {
    return [pscustomobject]@{ Ok = $false; Refus = $false; Lignes = (New-Object System.Collections.ArrayList); Sonde = $null }
}

function Set-Refus {
    param($Res, [string]$Texte)
    $null = $Res.Lignes.Add($Texte)
    $Res.Refus = $true
    $Res.Ok = $false
    return $Res
}

function Invoke-Installation {
    param($Ctx, $Instance, [string]$Adresse, [string]$Jeton, [bool]$AvecAgent, [bool]$AvecEnvoi, [bool]$ToutesInstances = $false)
    $res = New-Resultat
    $L = $res.Lignes
    $rien = Get-Texte $Ctx 'refus_rien_ecrit'

    # ---- 1. contrôler avant d'ecrire
    $motif = Test-DossierPaquetAdmis -Dossier $Ctx.Paquet
    if ($null -ne $motif) { return (Set-Refus $res ((Get-Texte $Ctx $motif @($Ctx.Paquet)) + ' ' + $rien)) }
    if (-not ($AvecAgent -or $AvecEnvoi)) { return (Set-Refus $res ((Get-Texte $Ctx 'refus_rien_coche') + ' ' + $rien)) }
    if ($null -eq $Instance) { return (Set-Refus $res ((Get-Texte $Ctx 'refus_instance') + ' ' + $rien)) }
    $srcHook = [System.IO.Path]::Combine($Ctx.Paquet, 'readyroom_agent.lua')
    $srcNoyau = [System.IO.Path]::Combine($Ctx.Paquet, 'readyroom_agent_noyau.lua')
    $srcReglages = [System.IO.Path]::Combine($Ctx.Paquet, 'readyroom_agent_reglages.lua')
    $dirEnvoi = [System.IO.Path]::Combine($Ctx.Paquet, 'envoi')
    $installeur = [System.IO.Path]::Combine($dirEnvoi, 'installer_envoi.ps1')
    $manque = @()
    if ($AvecAgent -and (-not [System.IO.File]::Exists($srcHook))) { $manque += 'readyroom_agent.lua' }
    if ($AvecAgent -and (-not [System.IO.File]::Exists($srcNoyau))) { $manque += 'readyroom_agent_noyau.lua' }
    if ($AvecAgent -and (-not [System.IO.File]::Exists($srcReglages))) { $manque += 'readyroom_agent_reglages.lua' }
    if ($AvecEnvoi -and (-not [System.IO.File]::Exists($installeur))) { $manque += 'envoi\installer_envoi.ps1' }
    if ($AvecEnvoi -and (-not [System.IO.File]::Exists([System.IO.Path]::Combine($dirEnvoi, 'readyroom_envoi.ps1')))) { $manque += 'envoi\readyroom_envoi.ps1' }
    if ($manque.Count -gt 0) { return (Set-Refus $res ((Get-Texte $Ctx 'refus_paquet_incomplet' @(($manque -join ', '))) + ' ' + $rien)) }

    $adr = $null
    $jetonUtile = ''
    $brute = $null
    $tache = $null
    $ailleurs = $null
    $cfgPaquet = [System.IO.Path]::Combine($dirEnvoi, 'readyroom_envoi.json')
    if ($AvecEnvoi) {
        $adr = ConvertTo-AdresseRoute -Ctx $Ctx -Saisie $Adresse
        if (-not $adr.Ok) { return (Set-Refus $res ($adr.Motif + ' ' + $rien)) }
        $tache = Get-TacheEnvoi -Nom $Ctx.NomTache
        $rep = Get-Reperes -Ctx $Ctx -Tache $tache
        $brute = Read-ConfigurationBrute -Chemin $rep.Config
        if (($null -eq $brute) -and ($rep.Config -ne $cfgPaquet)) { $brute = Read-ConfigurationBrute -Chemin $cfgPaquet }
        if (($tache.Existe) -and (-not [string]::IsNullOrEmpty($rep.ScriptTache)) -and (-not (Test-MemeChemin $rep.ScriptTache $rep.ScriptPaquet))) {
            $ailleurs = Get-RepertoireDe $rep.ScriptTache
        }
        $jetonUtile = ([string]$Jeton).Trim()
        if ($jetonUtile.Length -eq 0) {
            if (($null -ne $brute) -and $brute.ContainsKey('jeton') -and ($brute['jeton'] -is [string]) -and (([string]$brute['jeton']).Trim().Length -gt 0)) { $jetonUtile = ([string]$brute['jeton']).Trim() }
        }
        if ($jetonUtile.Length -eq 0) { return (Set-Refus $res ((Get-Texte $Ctx 'refus_jeton') + ' ' + $rien)) }
    }

    # ---- 2. l'agent : le noyau et les reglages (relus a chaque debut de mission), puis le chargeur (lu au demarrage de DCS, seulement s'il manque ou change)
    $enMarche = @(Get-ProcessusDcs).Count -gt 0
    if ($AvecAgent) {
        $cibles = @($Instance)
        if ($ToutesInstances) { $cibles = @(Get-InstancesPourAgent -Ctx $Ctx -Instance $Instance) }
        $echecAgent = $false
        $vChargeurPaquet = Get-VersionChargeur -Chemin $srcHook
        $vNouvelle = Get-VersionHook -Chemin $srcNoyau
        if ($null -eq $vNouvelle) { $vNouvelle = '?' }
        foreach ($cible in $cibles) {
            try {
                $ag = Get-AgentInstance -Instance $cible
                $versionAvant = $ag.Version
                if ($null -eq $versionAvant) { $versionAvant = '?' }
                $dest = $ag.Hook
                $dossierAgent = [System.IO.Path]::GetDirectoryName($ag.Noyau)
                $null = [System.IO.Directory]::CreateDirectory($dossierAgent)
                $null = [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($dest))
                # 1. le noyau
                Write-OctetsAtomique -Chemin $ag.Noyau -Octets ([System.IO.File]::ReadAllBytes($srcNoyau))
                $null = $L.Add((Get-Texte $Ctx 'inst_noyau_ok' @($ag.Noyau)))
                # 2. les reglages : ceux en place ne sont jamais touches ; sinon ceux du paquet, repris de l'agent 1.0.0 s'il y en avait un
                if ($ag.ReglagesExiste) { $null = $L.Add((Get-Texte $Ctx 'inst_reglages_gardes' @($ag.Reglages))) }
                else {
                    $anciens = $null
                    if (($ag.Existe) -and ($null -eq $ag.Chargeur)) { $anciens = Get-ReglagesDepuisHook -Chemin $dest }
                    $nr = New-TexteReglages -Modele ([System.IO.File]::ReadAllBytes($srcReglages)) -Anciens $anciens
                    Write-OctetsAtomique -Chemin $ag.Reglages -Octets ([byte[]]$nr.Octets)
                    $null = $L.Add((Get-Texte $Ctx 'inst_reglages_ok' @($ag.Reglages)))
                    if ($nr.Reprises.Count -gt 0) { $null = $L.Add((Get-Texte $Ctx 'inst_reglages_repris' @(($nr.Reprises -join ', ')))) }
                }
                $modeApres = Get-ModeHook -Chemin $ag.Reglages
                if (($modeApres -eq 'evenements') -or ($modeApres -eq 'eteint')) { $null = $L.Add((Get-Texte $Ctx 'inst_agent_mode' @($modeApres))) }
                # 3. le chargeur
                $ecrire = (-not $ag.Existe) -or ($null -eq $ag.Chargeur) -or ($ag.Chargeur -ne $vChargeurPaquet)
                $enMemoire = $false
                if (($ag.Existe) -and ($null -ne $ag.Chargeur)) {
                    $enMemoire = $true
                    $pose = Get-HeurePoseFichier -Chemin $dest
                    foreach ($p in @(Get-ProcessusDcs)) { if (($null -ne $p.DebutUtc) -and ($p.DebutUtc -lt $pose)) { $enMemoire = $false } }
                }
                if ($ecrire) {
                    Write-OctetsAtomique -Chemin $dest -Octets ([System.IO.File]::ReadAllBytes($srcHook))
                    $null = $L.Add((Get-Texte $Ctx 'inst_agent_ok' @($dest)))
                }
                else { $null = $L.Add((Get-Texte $Ctx 'inst_chargeur_inchange' @($ag.Chargeur))) }
                if ($enMarche) {
                    if ($ecrire -or (-not $enMemoire)) {
                        if ($ag.Existe) { $null = $L.Add((Get-Texte $Ctx 'inst_agent_prochain' @($vNouvelle, $versionAvant))) }
                        else { $null = $L.Add((Get-Texte $Ctx 'redemarrer_dcs')) }
                        $null = $L.Add((Get-Texte $Ctx 'inst_chargeur_dernier'))
                    }
                    else { $null = $L.Add((Get-Texte $Ctx 'inst_noyau_prochain' @($vNouvelle, $versionAvant))) }
                }
            }
            catch {
                $null = $L.Add((Get-Texte $Ctx 'inst_agent_echec' @((Get-ErreurInterne -Ex $_.Exception).GetType().Name)))
                $echecAgent = $true
            }
        }
        if ($echecAgent) { return $res }
    }

    # ---- 3. l'envoi
    if ($AvecEnvoi) {
        $dossierRr = Get-DossierEnregistrements -Instance $Instance
        $avant = $null
        if ([System.IO.File]::Exists($cfgPaquet)) { $avant = Read-OctetsPartages -Chemin $cfgPaquet }
        try {
            $null = [System.IO.Directory]::CreateDirectory($dossierRr)
            $nombres = [ordered]@{ 'purge_jours' = 30.0; 'stable_min' = 15.0; 'borne_extinction_s' = 90.0 }
            foreach ($cle in @($nombres.Keys)) {
                if (($null -ne $brute) -and $brute.ContainsKey($cle)) {
                    $x = $brute[$cle]
                    if ((($x -is [int]) -or ($x -is [long]) -or ($x -is [double]) -or ($x -is [decimal])) -and ($x -gt 0)) { $nombres[$cle] = [double]$x }
                }
            }
            $json = "{`r`n" +
            '  "adresse": ' + (ConvertTo-ChaineJson $adr.Adresse) + ",`r`n" +
            '  "jeton": ' + (ConvertTo-ChaineJson $jetonUtile) + ",`r`n" +
            '  "dossier": ' + (ConvertTo-ChaineJson $dossierRr) + ",`r`n" +
            '  "saved_games": ' + (ConvertTo-ChaineJson ([System.IO.Path]::GetDirectoryName($Instance.Chemin))) + ",`r`n" +
            '  "purge_jours": ' + (ConvertTo-NombreJson $nombres['purge_jours']) + ",`r`n" +
            '  "stable_min": ' + (ConvertTo-NombreJson $nombres['stable_min']) + ",`r`n" +
            '  "borne_extinction_s": ' + (ConvertTo-NombreJson $nombres['borne_extinction_s']) + "`r`n}`r`n"
            Write-FichierUtf8 -Chemin $cfgPaquet -Texte $json -AvecBom $false
        }
        catch {
            $null = $L.Add((Get-Texte $Ctx 'inst_config_echec' @((Get-ErreurInterne -Ex $_.Exception).GetType().Name)))
            return $res
        }
        $cfgOk = $null
        try { $cfgOk = Get-ConfigurationEnvoi -Chemin $cfgPaquet }
        catch {
            $m = [string]$_.Exception.Message
            try {
                if ($null -ne $avant) { [System.IO.File]::WriteAllBytes($cfgPaquet, [byte[]]$avant) }
                else { [System.IO.File]::Delete($cfgPaquet) }
            }
            catch { }
            $null = $L.Add((Get-Texte $Ctx 'inst_config_refusee' @((ConvertTo-MotifLisible $Ctx $m))))
            return $res
        }
        $null = $L.Add((Get-Texte $Ctx 'inst_config_ok' @($cfgPaquet)))
        $s = Invoke-ScriptEnvoi -Script $installeur -Parametres @{ Compte = $Ctx.Compte }
        foreach ($ligne in $s.Lignes) { if ($ligne.Trim().Length -gt 0) { $null = $L.Add($ligne) } }
        if ($s.Code -ne 0) {
            $null = $L.Add((Get-Texte $Ctx 'inst_tache_echec' @([string]$s.Code)))
            return $res
        }
        if ($null -ne $ailleurs) { $null = $L.Add((Get-Texte $Ctx 'inst_tache_deplacee' @($ailleurs))) }
        # ---- 4. la sonde
        $sonde = Invoke-Sonde -Ctx $Ctx -Adresse $cfgOk.Adresse -Jeton $cfgOk.Jeton
        $res.Sonde = $sonde
        foreach ($ligne in (Get-LignesSonde -Ctx $Ctx -Sonde $sonde)) { $null = $L.Add($ligne) }
    }
    $res.Ok = $true
    return $res
}

# ------------------------------------------------------------------ lancer une passe
function Invoke-PasseEnvoi {
    param($Ctx)
    $res = New-Resultat
    $L = $res.Lignes
    $tache = Get-TacheEnvoi -Nom $Ctx.NomTache
    if (-not $tache.Lisible) { $null = $L.Add((Get-Texte $Ctx 'illisible_droits')); return $res }
    if (-not $tache.Existe) { $null = $L.Add((Get-Texte $Ctx 'passe_sans_tache')); return $res }
    $rep = Get-Reperes -Ctx $Ctx -Tache $tache
    $position = Get-TailleFichier -Chemin $rep.Journal
    $revenue = $false
    try { $revenue = Start-TacheEnvoiEtAttendre -Nom $Ctx.NomTache -DelaiS 90 }
    catch {
        $null = $L.Add((Get-Texte $Ctx 'passe_echec' @((Get-ErreurInterne -Ex $_.Exception).GetType().Name)))
        return $res
    }
    $null = $L.Add((Get-Texte $Ctx 'passe_lancee'))
    if (-not $revenue) { $null = $L.Add((Get-Texte $Ctx 'passe_delai')) }
    $nouvelles = @(Read-LignesDepuis -Chemin $rep.Journal -Position $position)
    if ($nouvelles.Count -eq 0) { $null = $L.Add((Get-Texte $Ctx 'passe_aucune_ligne')) }
    else {
        $null = $L.Add((Get-Texte $Ctx 'passe_lignes'))
        foreach ($n in $nouvelles) { $null = $L.Add($n) }
    }
    $res.Ok = $true
    return $res
}

# ------------------------------------------------------------------ desinstaller
function Invoke-Desinstallation {
    param($Ctx, $Instance, [bool]$Tache, [bool]$Agent, [bool]$Config, [bool]$Enregistrements)
    $res = New-Resultat
    $L = $res.Lignes
    $ok = $true
    $enMarche = @(Get-ProcessusDcs).Count -gt 0
    $retireHook = $false
    if ($Tache) {
        $installeur = [System.IO.Path]::Combine($Ctx.Paquet, 'envoi', 'installer_envoi.ps1')
        if (-not [System.IO.File]::Exists($installeur)) { $null = $L.Add((Get-Texte $Ctx 'refus_paquet_incomplet' @('envoi\installer_envoi.ps1'))); $ok = $false }
        else {
            $s = Invoke-ScriptEnvoi -Script $installeur -Parametres @{ Desinstaller = $true }
            foreach ($ligne in $s.Lignes) { if ($ligne.Trim().Length -gt 0) { $null = $L.Add($ligne) } }
            if ($s.Code -ne 0) { $ok = $false }
        }
    }
    if ($Agent -and ($null -ne $Instance)) {
        $hook = Get-CheminHook -Instance $Instance
        $noyauI = Get-CheminNoyau -Instance $Instance
        $reglagesI = Get-CheminReglages -Instance $Instance
        try {
            if ([System.IO.File]::Exists($hook)) {
                [System.IO.File]::Delete($hook)
                $retireHook = $true
                $null = $L.Add((Get-Texte $Ctx 'desinst_agent_ok' @($hook)))
            }
            else { $null = $L.Add((Get-Texte $Ctx 'desinst_agent_absent')) }
            if ([System.IO.File]::Exists($noyauI)) {
                [System.IO.File]::Delete($noyauI)
                $null = $L.Add((Get-Texte $Ctx 'desinst_noyau_ok' @($noyauI)))
            }
            if ([System.IO.File]::Exists($reglagesI)) {
                # les reglages ne sont pas perdus : ils vont dans le dossier « corbeille » du paquet
                $corbeille = [System.IO.Path]::Combine($Ctx.Paquet, 'corbeille')
                $null = [System.IO.Directory]::CreateDirectory($corbeille)
                $sauve = [System.IO.Path]::Combine($corbeille, 'readyroom_agent_reglages.' + $Instance.Nom + '.lua')
                if ([System.IO.File]::Exists($sauve)) { [System.IO.File]::Delete($sauve) }
                [System.IO.File]::Move($reglagesI, $sauve)
                $null = $L.Add((Get-Texte $Ctx 'desinst_reglages_ok' @($sauve)))
            }
            $dossierAgentI = [System.IO.Path]::GetDirectoryName($noyauI)
            if ([System.IO.Directory]::Exists($dossierAgentI)) {
                if (@([System.IO.Directory]::GetFileSystemEntries($dossierAgentI)).Count -eq 0) { [System.IO.Directory]::Delete($dossierAgentI) }
            }
        }
        catch { $null = $L.Add((Get-Texte $Ctx 'desinst_agent_echec' @((Get-ErreurInterne -Ex $_.Exception).GetType().Name))); $ok = $false }
    }
    if ($Config) {
        $cfg = [System.IO.Path]::Combine($Ctx.Paquet, 'envoi', 'readyroom_envoi.json')
        try {
            if ([System.IO.File]::Exists($cfg)) {
                [System.IO.File]::Delete($cfg)
                $null = $L.Add((Get-Texte $Ctx 'desinst_config_ok' @($cfg)))
            }
            else { $null = $L.Add((Get-Texte $Ctx 'desinst_config_absente')) }
        }
        catch { $null = $L.Add((Get-Texte $Ctx 'desinst_config_echec' @((Get-ErreurInterne -Ex $_.Exception).GetType().Name))); $ok = $false }
    }
    if ($Enregistrements -and ($null -ne $Instance)) {
        $dossier = Get-DossierEnregistrements -Instance $Instance
        $n = 0
        try {
            if ([System.IO.Directory]::Exists($dossier)) {
                foreach ($f in (New-Object System.IO.DirectoryInfo($dossier)).GetFiles()) {
                    if ($f.Name -match '(?i)\.rrlog(\.(envoye|sansjoueur|refuse))?$') {
                        [System.IO.File]::Delete($f.FullName)
                        $n++
                    }
                }
            }
            $null = $L.Add((Get-Texte $Ctx 'desinst_rrlog_ok' @([string]$n, $dossier)))
        }
        catch { $null = $L.Add((Get-Texte $Ctx 'desinst_rrlog_echec' @((Get-ErreurInterne -Ex $_.Exception).GetType().Name))); $ok = $false }
    }
    $rep = Get-Reperes -Ctx $Ctx -Tache $null
    $ext = Get-EtatExtinction -Ctx $Ctx -Reperes $rep
    if ($ext.Couleur -ne 'gris') { $null = $L.Add((Get-Texte $Ctx 'desinst_extinction')) }
    if ($enMarche -and $retireHook) { $null = $L.Add((Get-Texte $Ctx 'redemarrer_dcs_retrait')) }
    $res.Ok = $ok
    return $res
}


# ------------------------------------------------------------------ tester la liaison (le geste), l'adresse en place
function Get-AdresseEnPlace {
    param($Ctx)
    # l'adresse de la configuration en place (celle de la tache, sinon celle du paquet), pour pre-remplir le formulaire ; '' s'il n'y en a pas
    $tache = Get-TacheEnvoi -Nom $Ctx.NomTache
    $rep = Get-Reperes -Ctx $Ctx -Tache $tache
    $brute = Read-ConfigurationBrute -Chemin $rep.Config
    if (($null -eq $brute) -and ($rep.Source -eq 'tache')) { $brute = Read-ConfigurationBrute -Chemin ([System.IO.Path]::Combine($Ctx.Paquet, 'envoi', 'readyroom_envoi.json')) }
    if (($null -ne $brute) -and $brute.ContainsKey('adresse') -and ($brute['adresse'] -is [string])) { return ([string]$brute['adresse']).Trim() }
    return ''
}

function Invoke-TestLiaison {
    param($Ctx)
    # la sonde sur l'adresse et le jeton de la configuration en place ; sans configuration valide, elle dit pourquoi et ne fait rien
    $res = New-Resultat
    $L = $res.Lignes
    $tache = Get-TacheEnvoi -Nom $Ctx.NomTache
    $rep = Get-Reperes -Ctx $Ctx -Tache $tache
    $cfg = $null
    try { $cfg = Get-ConfigurationEnvoi -Chemin $rep.Config }
    catch {
        $null = $L.Add((Get-Texte $Ctx 'tester_sans_config'))
        $null = $L.Add((ConvertTo-MotifLisible $Ctx ([string]$_.Exception.Message)))
        return $res
    }
    $sonde = Invoke-Sonde -Ctx $Ctx -Adresse $cfg.Adresse -Jeton $cfg.Jeton
    $res.Sonde = $sonde
    foreach ($ligne in (Get-LignesSonde -Ctx $Ctx -Sonde $sonde)) { $null = $L.Add($ligne) }
    $res.Ok = ($sonde.Verdict -eq 'jeton_accepte')
    return $res
}

# ------------------------------------------------------------------ le diagnostic
function Get-Diagnostic {
    param($Ctx, $Instance)
    $L = New-Object System.Collections.ArrayList
    $info = Get-InfosMachine
    $situation = Get-Situation -Ctx $Ctx
    if ($null -eq $Instance) { $Instance = $situation.Proposee }
    $null = $L.Add((Get-Texte $Ctx 'diag_titre'))
    $null = $L.Add((Get-Texte $Ctx 'credit'))
    $null = $L.Add((Get-Texte $Ctx 'diag_date' @((Get-DateIso ([DateTime]::UtcNow)))))
    $null = $L.Add((Get-Texte $Ctx 'diag_version' @($Ctx.Version)))
    $null = $L.Add((Get-Texte $Ctx 'diag_machine' @($info.Machine)))
    $null = $L.Add((Get-Texte $Ctx 'diag_windows' @($info.Windows)))
    $null = $L.Add((Get-Texte $Ctx 'diag_powershell' @($info.PowerShell)))
    $null = $L.Add((Get-Texte $Ctx 'diag_langue' @($Ctx.Langue)))
    if (@($info.Politiques).Count -gt 0) { $null = $L.Add((Get-Texte $Ctx 'diag_politiques' @((@($info.Politiques) -join ' ; ')))) }
    $null = $L.Add((Get-Texte $Ctx 'diag_compte' @($Ctx.Compte)))
    $mots = @(Get-MotsSavedGames -Ctx $Ctx)
    $null = $L.Add((Get-Texte $Ctx 'diag_saved_games' @($mots[0], $mots[1])))
    $null = $L.Add((Get-Texte $Ctx 'diag_paquet' @($Ctx.Paquet)))
    if ($situation.Instances.Count -eq 0) { $null = $L.Add((Get-Texte $Ctx 'diag_instances_aucune' @($Ctx.Compte, $mots[0]))) }
    else {
        $noms = @()
        foreach ($i in $situation.Instances) { $noms += $i.Nom }
        $choisie = '-'
        if ($null -ne $Instance) { $choisie = $Instance.Nom }
        $null = $L.Add((Get-Texte $Ctx 'diag_instances' @(($noms -join ', '), $choisie)))
    }
    # le jeton : seulement present ou absent
    $tache = Get-TacheEnvoi -Nom $Ctx.NomTache
    $rep = Get-Reperes -Ctx $Ctx -Tache $tache
    $brute = Read-ConfigurationBrute -Chemin $rep.Config
    $jeton = ''
    if (($null -ne $brute) -and $brute.ContainsKey('jeton') -and ($brute['jeton'] -is [string])) { $jeton = [string]$brute['jeton'] }
    if ($jeton.Trim().Length -gt 0) { $null = $L.Add((Get-Texte $Ctx 'diag_jeton_present')) } else { $null = $L.Add((Get-Texte $Ctx 'diag_jeton_absent')) }
    $null = $L.Add('')
    foreach ($e in @(Get-Etats -Ctx $Ctx -Instance $Instance)) {
        $nomEtat = Get-Texte $Ctx $e.Cle
        $couleur = Get-Texte $Ctx ('couleur_' + $e.Couleur)
        $null = $L.Add('[' + $couleur + '] ' + $nomEtat + ' : ' + $e.Titre)
        if ($e.Detail.Length -gt 0) { $null = $L.Add('    ' + $e.Detail) }
        foreach ($f in @($e.Faits)) { $null = $L.Add('    - ' + $f) }
    }
    $null = $L.Add('')
    if ($null -ne $Ctx.Sonde) {
        $null = $L.Add((Get-Texte $Ctx 'diag_sonde' @((Get-DateIso $Ctx.Sonde.Heure), $Ctx.Sonde.Adresse)))
        foreach ($t in (Get-LignesSonde -Ctx $Ctx -Sonde $Ctx.Sonde)) { $null = $L.Add('    ' + $t) }
    }
    else { $null = $L.Add((Get-Texte $Ctx 'diag_sonde_aucune')) }
    $texte = ($L.ToArray() -join "`r`n") + "`r`n"
    if ($jeton.Trim().Length -gt 0) { $texte = Remove-Jeton -Texte $texte -Jeton $jeton.Trim() }
    return $texte
}

function Save-Diagnostic {
    param($Ctx, [string]$Texte)
    # le diagnostic, a cote du paquet : diagnostic_<AAAAMMJJ-HHMMSS>.txt (UTF-8 avec BOM, pour que le Bloc-notes lise les accents)
    $nom = 'diagnostic_' + [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss', [System.Globalization.CultureInfo]::InvariantCulture) + '.txt'
    $chemin = [System.IO.Path]::Combine($Ctx.Paquet, $nom)
    Write-FichierUtf8 -Chemin $chemin -Texte $Texte -AvecBom $true
    return $chemin
}
