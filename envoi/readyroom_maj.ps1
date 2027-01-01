<#
readyroom_maj.ps1 -- v1.3.0 -- 13 decembre 2026
La mise a jour de l'agent par l'envoi : le SEUL chemin de code qui pose les fichiers de l'agent. Il est charge par '.' (dot-source) par
readyroom_envoi.ps1 (la tache planifiee) et par assistant\noyau.ps1 (les boutons " Installer ou mettre a jour ", " Mettre a jour " et
" Revenir a la version precedente "). Ce fichier ne s'execute pas seul.

Ce qu'il fait : demander a la Ready Room quelle version est designee (GET .../api/agent/version), decider, telecharger l'archive de la
release officielle (adresse CONSTRUITE ici, jamais recue), verifier son SHA-256 avant de l'ouvrir, la deplier sans rien ecrire en vrac,
puis poser les fichiers (le paquet en place et le noyau, le chargeur et les reglages de chaque instance ou l'agent est pose), chacun par
ecriture a cote puis renommage, en gardant la version en place dans maj\precedente\ pour tout rendre en cas d'erreur ou a la demande.
Il n'evalue jamais de texte comme du code, ne change ni la tache planifiee, ni le registre, ni le pare-feu, et n'envoie jamais le jeton
ailleurs qu'a la Ready Room.

Windows PowerShell 5.1 et PowerShell 7, sans module. ASCII pur (5.1 lit un fichier sans BOM dans la page de code du systeme).
L'appelant fournit Get-ErreurInterne et, pour le journal, $script:MajJournal (un bloc qui recoit une ligne de texte).
#>

Add-Type -AssemblyName System.Net.Http
Add-Type -AssemblyName System.IO.Compression

# ------------------------------------------------------------------ les constantes (le banc remplace les trois premieres dans sa copie)
$script:MajOrigine = 'https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/releases/download/'
$script:MajRedirectionSchema = 'https'
$script:MajRedirectionHotes = @('objects.githubusercontent.com', 'release-assets.githubusercontent.com')
$script:MajRedirectionPort = 443
$script:MajTailleMax = 20971520              # 20 Mio : l'archive
$script:MajTailleDeplieeMax = 104857600      # 100 Mio : tout ce que l'archive deplie
$script:MajEntreesMax = 2000
$script:MajDelaiAppelS = 15                  # l'appel de la version : delai court
$script:MajDelaiTelechargementS = 120        # le telechargement, en tout
$script:MajIntervalleAppelS = 3600           # au plus un appel par heure (sauf apres un .rrlog poste)
$script:MajVerrouMinutes = 30                # un verrou plus vieux est repris
$script:MajEtatVerrouAttenteMs = 3000        # l'ecriture de etat.json attend au plus ce delai le verrou court de l'etat
$script:MajEtatVerrouAgeS = 30               # un verrou de l'etat plus vieux est repris
$script:MajEtatsValides = @('a-jour', 'disponible', 'installee', 'manuelle', 'echec')
$script:MajCodesDeterministes = @('sha', 'archive', 'taille', 'manifeste', 'tache', 'dotnet')    # un echec qui se reproduirait a l'identique (contrat 3.5)
$script:MajJournal = $null

function Write-MajLog {
    param([string]$Texte)
    if ($null -ne $script:MajJournal) { & $script:MajJournal $Texte }
}

# ------------------------------------------------------------------ outils moves de l'assistant (un seul texte)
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

# ------------------------------------------------------------------ les versions, le manifeste
function ConvertFrom-VersionRelease {
    param($Texte)
    # " RRA-V<x>.<y>.<z> " (entiers sans zero de tete) -> System.Version ; $null si la forme n'est pas exactement celle-la
    if (($null -eq $Texte) -or ($Texte -isnot [string])) { return $null }
    $m = [regex]::Match($Texte, '\ARRA-V(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\z')
    if (-not $m.Success) { return $null }
    return (New-Object System.Version([int]$m.Groups[1].Value, [int]$m.Groups[2].Value, [int]$m.Groups[3].Value))
}

function Read-MajManifeste {
    param([string]$Chemin)
    # maj.json -> { Version (texte) ; Objet (System.Version) ; Tache (entier) ; Chargeur (texte) } ; $null s'il manque ou n'est pas conforme
    try {
        if (-not [System.IO.File]::Exists($Chemin)) { return $null }
        $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($Chemin, (New-Object System.Text.UTF8Encoding($false))))
        if (($null -eq $o) -or ($o -isnot [System.Management.Automation.PSCustomObject])) { return $null }
        $pv = $o.PSObject.Properties['version']
        $pt = $o.PSObject.Properties['tache']
        $pc = $o.PSObject.Properties['chargeur']
        if (($null -eq $pv) -or ($null -eq $pt) -or ($null -eq $pc)) { return $null }
        $v = ConvertFrom-VersionRelease -Texte $pv.Value
        if ($null -eq $v) { return $null }
        if ((($pt.Value -isnot [int]) -and ($pt.Value -isnot [long])) -or ($pt.Value -lt 0)) { return $null }
        if (($pc.Value -isnot [string]) -or ($pc.Value.Length -eq 0)) { return $null }
        return [pscustomobject]@{ Version = [string]$pv.Value; Objet = $v; Tache = [int]$pt.Value; Chargeur = [string]$pc.Value }
    }
    catch { return $null }
}

function Get-MajSha256 {
    param([byte[]]$Octets)
    $h = [System.Security.Cryptography.SHA256]::Create()
    try { $brut = $h.ComputeHash($Octets) }
    finally { $h.Dispose() }
    return ([System.BitConverter]::ToString($brut) -replace '-', '').ToLowerInvariant()
}

function Get-MajHeure {
    return [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
}

# ------------------------------------------------------------------ l'etat, sous <paquet>\maj\
function Get-MajDossier {
    param([string]$Paquet)
    return [System.IO.Path]::Combine($Paquet, 'maj')
}

function Read-MajEtat {
    param([string]$Paquet)
    # etat.json -> table des cles connues (texte, ou booleen pour chargeur_en_attente et designee_maintenant) ; $null s'il manque ou ne se lit pas
    $f = [System.IO.Path]::Combine((Get-MajDossier -Paquet $Paquet), 'etat.json')
    try {
        if (-not [System.IO.File]::Exists($f)) { return $null }
        $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($f, (New-Object System.Text.UTF8Encoding($false))))
        if (($null -eq $o) -or ($o -isnot [System.Management.Automation.PSCustomObject])) { return $null }
        $res = @{}
        foreach ($cle in 'etat', 'code', 'detail', 'heure', 'dernier_appel', 'appel', 'designee_version', 'designee_sha256', 'designee_mode', 'heure_install') {
            $p = $o.PSObject.Properties[$cle]
            if (($null -ne $p) -and ($null -ne $p.Value) -and ($p.Value -is [string])) { $res[$cle] = [string]$p.Value }
            elseif (($null -ne $p) -and ($p.Value -is [DateTime])) { $res[$cle] = ([DateTime]$p.Value).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture) }  # PowerShell 7 lit une date ISO comme une date
            else { $res[$cle] = '' }
        }
        if ($script:MajEtatsValides -cnotcontains $res['etat']) { $res['etat'] = 'a-jour' }
        foreach ($cle in 'chargeur_en_attente', 'designee_maintenant') {
            $p = $o.PSObject.Properties[$cle]
            $res[$cle] = (($null -ne $p) -and ($p.Value -is [bool]) -and $p.Value)
        }
        return $res
    }
    catch { return $null }
}

function Enter-MajEtatVerrou {
    param([string]$Dossier)
    # le verrou COURT de etat.json (assistant et tache s'y croisent) : rend le flux, ou $null si on ne l'a pas eu dans le delai. Repris au bout de 30 s.
    $f = [System.IO.Path]::Combine($Dossier, 'etat.verrou')
    $fin = [DateTime]::UtcNow.AddMilliseconds($script:MajEtatVerrouAttenteMs)
    while ($true) {
        try { return (New-Object System.IO.FileStream($f, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::Read)) }
        catch {
            try {
                $fi = New-Object System.IO.FileInfo($f)
                if ($fi.Exists -and (([DateTime]::UtcNow - $fi.LastWriteTimeUtc).TotalSeconds -gt $script:MajEtatVerrouAgeS)) { [System.IO.File]::Delete($f) }
            }
            catch { }
        }
        if ([DateTime]::UtcNow -ge $fin) { return $null }
        [System.Threading.Thread]::Sleep(25)
    }
}

function Save-MajEtat {
    param([string]$Paquet, [hashtable]$Changes)
    # fusionne $Changes dans etat.json (ecriture a cote puis renommage, sous le verrou court de l'etat) ; une erreur d'ecriture est dite au journal, jamais levee
    $flux = $null
    $dossier = Get-MajDossier -Paquet $Paquet
    try {
        $null = [System.IO.Directory]::CreateDirectory($dossier)
        $flux = Enter-MajEtatVerrou -Dossier $dossier
        if ($null -eq $flux) { Write-MajLog 'verrou de l etat non obtenu : ecriture quand meme' }
        $etat = Read-MajEtat -Paquet $Paquet
        if ($null -eq $etat) {
            $etat = @{ etat = ''; code = ''; detail = ''; heure = ''; dernier_appel = ''; appel = ''; designee_version = ''; designee_sha256 = ''; designee_mode = ''
                heure_install = ''; chargeur_en_attente = $false; designee_maintenant = $false }
        }
        foreach ($k in @($Changes.Keys)) { $etat[$k] = $Changes[$k] }
        $o = [ordered]@{}
        foreach ($k in 'etat', 'code', 'detail', 'heure', 'dernier_appel', 'appel', 'designee_version', 'designee_sha256', 'designee_mode', 'designee_maintenant', 'chargeur_en_attente', 'heure_install') {
            $o[$k] = $etat[$k]
        }
        $texte = ConvertTo-Json -InputObject $o -Compress
        Write-OctetsAtomique -Chemin ([System.IO.Path]::Combine($dossier, 'etat.json')) -Octets ((New-Object System.Text.UTF8Encoding($false)).GetBytes($texte + "`n"))
    }
    catch { Write-MajLog ('etat de la mise a jour non ecrit : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
    finally {
        if ($null -ne $flux) {
            try { $flux.Dispose() } catch { }
            try { [System.IO.File]::Delete([System.IO.Path]::Combine($dossier, 'etat.verrou')) } catch { }
        }
    }
}

# ------------------------------------------------------------------ l'appel : GET <adresse>/version
function Get-MajAdresseVersion {
    param([string]$AdresseRrlog)
    # le dernier segment " rrlog " devient " version " (meme hote, meme chemin) ; $null si l'adresse n'a pas cette forme
    if (($AdresseRrlog.IndexOf('?') -ge 0) -or ($AdresseRrlog.IndexOf('#') -ge 0)) { return $null }
    $m = [regex]::Match($AdresseRrlog, '\A(.*/)rrlog/?\z')
    if (-not $m.Success) { return $null }
    return ($m.Groups[1].Value + 'version')
}

function ConvertFrom-ReponseVersion {
    param([byte[]]$Octets)
    # le JSON du contrat -> { Version ; Sha256 ; Mode ; Maintenant } ; $null s'il est hors forme
    try {
        if (($null -eq $Octets) -or ($Octets.Length -eq 0) -or ($Octets.Length -gt 65536)) { return $null }
        $o = ConvertFrom-Json -InputObject ((New-Object System.Text.UTF8Encoding($false)).GetString($Octets))
        if (($null -eq $o) -or ($o -isnot [System.Management.Automation.PSCustomObject])) { return $null }
        $pv = $o.PSObject.Properties['version']
        $ps = $o.PSObject.Properties['sha256']
        if (($null -eq $pv) -or ($null -eq $ps)) { return $null }
        $version = $null
        $sha = $null
        if (($null -eq $pv.Value) -and ($null -eq $ps.Value)) { }
        else {
            if ($null -eq (ConvertFrom-VersionRelease -Texte $pv.Value)) { return $null }
            if (($ps.Value -isnot [string]) -or ($ps.Value -cnotmatch '\A[0-9a-f]{64}\z')) { return $null }
            $version = [string]$pv.Value
            $sha = [string]$ps.Value
        }
        $mode = $null
        $pm = $o.PSObject.Properties['mode']
        if (($null -ne $pm) -and ($null -ne $pm.Value)) {
            if (($pm.Value -isnot [string]) -or (($pm.Value -ne 'prevenir') -and ($pm.Value -ne 'automatique'))) { return $null }
            $mode = [string]$pm.Value
        }
        $maint = $false
        $pn = $o.PSObject.Properties['maintenant']
        if ($null -ne $pn) {
            if ($pn.Value -isnot [bool]) { return $null }
            $maint = [bool]$pn.Value
        }
        return [pscustomobject]@{ Version = $version; Sha256 = $sha; Mode = $mode; Maintenant = $maint }
    }
    catch { return $null }
}

function Invoke-MajAppel {
    param([string]$Adresse, [string]$Jeton, $Entetes)
    # rend { Code (0 si aucune reponse) ; Reponse (voir ConvertFrom-ReponseVersion, ou $null) ; Erreur }
    $client = $null
    $req = $null
    try {
        $h = New-Object System.Net.Http.HttpClientHandler
        $h.AllowAutoRedirect = $false
        $client = New-Object System.Net.Http.HttpClient($h)
        $client.Timeout = [TimeSpan]::FromSeconds($script:MajDelaiAppelS)
        $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Get, $Adresse)
        $null = $req.Headers.TryAddWithoutValidation('Authorization', 'Bearer ' + $Jeton)
        foreach ($k in @($Entetes.Keys)) { $null = $req.Headers.TryAddWithoutValidation([string]$k, [string]$Entetes[$k]) }
        $rep = $client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
        try {
            $code = [int]$rep.StatusCode
            if ($code -ne 200) { return [pscustomobject]@{ Code = $code; Reponse = $null; Erreur = '' } }
            $lg = $rep.Content.Headers.ContentLength
            if (($null -ne $lg) -and ($lg -gt 65536)) { return [pscustomobject]@{ Code = $code; Reponse = $null; Erreur = 'reponse trop grosse' } }
            $brut = $rep.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
            return [pscustomobject]@{ Code = $code; Reponse = (ConvertFrom-ReponseVersion -Octets $brut); Erreur = '' }
        }
        finally { $rep.Dispose() }
    }
    catch {
        return [pscustomobject]@{ Code = 0; Reponse = $null; Erreur = (Get-ErreurInterne -Ex $_.Exception).GetType().Name }
    }
    finally {
        if ($null -ne $req) { $req.Dispose() }
        if ($null -ne $client) { $client.Dispose() }
    }
}

# ------------------------------------------------------------------ la decision (contrat 3.1)
function Get-MajDecision {
    param($Installee, $Reponse, [string]$ModeLocal, [bool]$Pilotage, $EtatPrecedent)
    # $Installee : System.Version de l'agent en place ; $Reponse : la reponse conforme.
    # rend { Action = 'a-jour' | 'disponible' | 'installer' | 'garder' ; Mode (le mode effectif) ; Raison }
    $modeEff = $ModeLocal
    if ($Pilotage -and ($null -ne $Reponse.Mode)) { $modeEff = $Reponse.Mode }
    if ($null -eq $Reponse.Version) { return [pscustomobject]@{ Action = 'a-jour'; Mode = $modeEff; Raison = 'rien designe' } }
    $d = ConvertFrom-VersionRelease -Texte $Reponse.Version
    if ($d.CompareTo($Installee) -le 0) { return [pscustomobject]@{ Action = 'a-jour'; Mode = $modeEff; Raison = 'version designee egale ou plus ancienne' } }
    $maintenant = ($Pilotage -and $Reponse.Maintenant)
    if (($modeEff -ne 'automatique') -and (-not $maintenant)) { return [pscustomobject]@{ Action = 'disponible'; Mode = $modeEff; Raison = 'mode prevenir' } }
    # un retour en arriere voulu (bouton de l'assistant) : la meme version, designee avec le meme SHA-256, n'est pas reinstallee d'elle-meme
    if (($null -ne $EtatPrecedent) -and ($EtatPrecedent.code -eq 'retour') -and ($EtatPrecedent.designee_version -eq $Reponse.Version) -and ($EtatPrecedent.designee_sha256 -eq $Reponse.Sha256) -and (-not $maintenant)) {
        return [pscustomobject]@{ Action = 'disponible'; Mode = $modeEff; Raison = 'retour voulu' }
    }
    # contrat 3.5 : la meme version designee avec le meme SHA-256, deja refusee : un echec qui se reproduirait a l'identique (SHA-256 faux, archive refusee,
    # tache qui change...) n'est pas retente, meme avec " maintenant " ; un echec passager (reseau, fichier verrouille) l'est a l'appel suivant
    if (($null -ne $EtatPrecedent) -and ($EtatPrecedent.designee_version -eq $Reponse.Version) -and ($EtatPrecedent.designee_sha256 -eq $Reponse.Sha256)) {
        if ($EtatPrecedent.etat -eq 'manuelle') { return [pscustomobject]@{ Action = 'garder'; Mode = $modeEff; Raison = 'mise a jour manuelle deja demandee' } }
        if (($EtatPrecedent.etat -eq 'echec') -and ($script:MajCodesDeterministes -ccontains $EtatPrecedent.code)) {
            return [pscustomobject]@{ Action = 'garder'; Mode = $modeEff; Raison = 'echec deterministe, meme version et meme SHA-256' }
        }
    }
    return [pscustomobject]@{ Action = 'installer'; Mode = $modeEff; Raison = $(if ($maintenant) { 'maintenant' } else { 'automatique' }) }
}

# ------------------------------------------------------------------ le telechargement
function New-MajEchec {
    param([string]$Code, [string]$Detail)
    return [pscustomobject]@{ Ok = $false; Code = $Code; Detail = $Detail; Octets = $null }
}

function Get-MajTexteEchec {
    param([string]$Code)
    # la raison, courte, sans chemin ni nom (elle part dans l'en-tete X-RR-Agent-Detail)
    switch ($Code) {
        'telechargement' { return 'telechargement impossible' }
        'taille' { return 'archive trop grosse' }
        'redirection' { return 'redirection refusee' }
        'sha' { return 'somme de controle differente de celle de la Ready Room' }
        'archive' { return 'archive refusee' }
        'manifeste' { return 'maj.json absent ou d une autre version dans l archive' }
        'tache' { return 'la tache planifiee change : mettre a jour depuis l assistant' }
        'paquet' { return 'paquet incomplet' }
        'pose' { return 'installation impossible : la version precedente est rendue' }
        'retour' { return 'retour arriere incomplet' }
        'verrou' { return 'une autre installation est en cours' }
        'dotnet' { return '.NET Framework 4.7.2 ou plus requis' }
        'ancienne' { return 'version non plus recente que celle installee' }
        'precedente' { return 'sauvegarde precedente refusee : rien n est ecrit' }
        'interrompue' { return 'pose interrompue : la version precedente est rendue' }
        'aucune' { return 'rien a installer' }
        default { return 'erreur' }
    }
}

function Get-AdresseRelease {
    param([string]$Version)
    # l'adresse de l'archive de la release officielle, CONSTRUITE depuis la version (forme stricte) ; $null si la forme n'est pas la bonne
    if ($null -eq (ConvertFrom-VersionRelease -Texte $Version)) { return $null }
    return ($script:MajOrigine + $Version + '/ReadyRoom-Agent-' + $Version + '.zip')
}

function Test-MajAdresseAdmise {
    param([string]$Adresse, [bool]$Redirection)
    # la premiere adresse : https (ou, pour la copie du banc dont la constante vise 127.0.0.1, http sur cette adresse) ;
    # une redirection : le schema, le port (443) et l'hote de la constante, jamais http: en production
    $u = $null
    if (-not [System.Uri]::TryCreate($Adresse, [System.UriKind]::Absolute, [ref]$u)) { return $false }
    if ($u.UserInfo.Length -gt 0) { return $false }
    if (-not $Redirection) {
        $o = $null
        if (-not [System.Uri]::TryCreate($script:MajOrigine, [System.UriKind]::Absolute, [ref]$o)) { return $false }
        return (($u.Scheme -eq $o.Scheme) -and ($u.Host -eq $o.Host) -and ($u.Port -eq $o.Port))
    }
    if ($u.Scheme -ne $script:MajRedirectionSchema) { return $false }
    if ($u.Port -ne $script:MajRedirectionPort) { return $false }
    foreach ($hote in $script:MajRedirectionHotes) { if ($u.Host -eq $hote) { return $true } }
    return $false
}

function Get-MajRelease {
    param([string]$Version)
    # telecharge l'archive : rend { Ok ; Octets ; Code ; Detail }. HTTPS, redirections suivies une a une (5 au plus), 20 Mio au plus,
    # delai borne ; AUCUN en-tete d'authentification : le jeton de la Ready Room ne part jamais vers GitHub.
    $adresse = Get-AdresseRelease -Version $Version
    if (($null -eq $adresse) -or (-not (Test-MajAdresseAdmise -Adresse $adresse -Redirection $false))) { return (New-MajEchec 'telechargement' 'adresse refusee') }
    $client = $null
    $cts = $null
    try {
        $h = New-Object System.Net.Http.HttpClientHandler
        $h.AllowAutoRedirect = $false
        $client = New-Object System.Net.Http.HttpClient($h)
        $client.Timeout = [TimeSpan]::FromSeconds($script:MajDelaiTelechargementS)
        $cts = New-Object System.Threading.CancellationTokenSource
        $cts.CancelAfter([int]($script:MajDelaiTelechargementS * 1000))
        $saut = 0
        while ($true) {
            $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Get, $adresse)
            try {
                $rep = $client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead, $cts.Token).GetAwaiter().GetResult()
                try {
                    $code = [int]$rep.StatusCode
                    if (($code -eq 301) -or ($code -eq 302) -or ($code -eq 303) -or ($code -eq 307) -or ($code -eq 308)) {
                        $saut++
                        $loc = $rep.Headers.Location
                        if (($saut -gt 5) -or ($null -eq $loc)) { return (New-MajEchec 'redirection' 'trop de redirections ou sans destination') }
                        if (-not $loc.IsAbsoluteUri) { $loc = New-Object System.Uri((New-Object System.Uri($adresse)), $loc) }
                        $cible = $loc.AbsoluteUri
                        if (-not (Test-MajAdresseAdmise -Adresse $cible -Redirection $true)) { return (New-MajEchec 'redirection' 'redirection vers une adresse refusee') }
                        $adresse = $cible
                        continue
                    }
                    if ($code -ne 200) { return (New-MajEchec 'telechargement' ('reponse ' + $code)) }
                    $lg = $rep.Content.Headers.ContentLength
                    if (($null -ne $lg) -and ($lg -gt $script:MajTailleMax)) { return (New-MajEchec 'taille' 'archive plus grosse que 20 Mio') }
                    $flux = $rep.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
                    try {
                        $ms = New-Object System.IO.MemoryStream
                        $tampon = New-Object byte[] 65536
                        while ($true) {
                            $k = $flux.ReadAsync($tampon, 0, $tampon.Length, $cts.Token).GetAwaiter().GetResult()
                            if ($k -le 0) { break }
                            $ms.Write($tampon, 0, $k)
                            if ($ms.Length -gt $script:MajTailleMax) { return (New-MajEchec 'taille' 'archive plus grosse que 20 Mio') }
                        }
                        $octets = $ms.ToArray()
                        $ms.Dispose()
                        return [pscustomobject]@{ Ok = $true; Code = ''; Detail = ''; Octets = $octets }
                    }
                    finally { $flux.Dispose() }
                }
                finally { $rep.Dispose() }
            }
            finally { $req.Dispose() }
        }
    }
    catch { return (New-MajEchec 'telechargement' ((Get-ErreurInterne -Ex $_.Exception).GetType().Name)) }
    finally {
        if ($null -ne $cts) { $cts.Dispose() }
        if ($null -ne $client) { $client.Dispose() }
    }
}

# ------------------------------------------------------------------ l'ouverture : lue sans rien ecrire en vrac
function Test-MajNomEntree {
    param([string]$Nom, [string]$Prefixe)
    # vrai si l'entree est sous le prefixe, sans " .. ", sans chemin absolu ni lettre de lecteur, sans barre inverse, sans nom reserve de Windows
    if (-not $Nom.StartsWith($Prefixe, [System.StringComparison]::Ordinal)) { return $false }
    if (($Nom.IndexOf('\') -ge 0) -or ($Nom.IndexOf(':') -ge 0) -or ($Nom.IndexOf([char]0) -ge 0)) { return $false }
    $rel = $Nom.Substring($Prefixe.Length)
    if ($rel.Length -eq 0) { return $true }
    foreach ($seg in $rel.TrimEnd('/').Split('/')) {
        if (($seg.Length -eq 0) -or ($seg -eq '.') -or ($seg -eq '..')) { return $false }
        if (($seg.EndsWith('.')) -or ($seg.EndsWith(' '))) { return $false }
        if ($seg -match '(?i)\A(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?\z') { return $false }
    }
    return $true
}

function Test-MajEntreeProtegee {
    param([string]$Rel)
    # ce que l'archive ne doit jamais ecrire : la configuration, les journaux, le verrou, les ordres gardes, les preferences de l'assistant, le dossier maj\ et la corbeille
    $r = $Rel.ToLowerInvariant()
    if (($r -eq 'maj') -or $r.StartsWith('maj/') -or ($r -eq 'corbeille') -or $r.StartsWith('corbeille/')) { return $true }
    if (($r -eq 'readyroom_assistant.json') -or ($r -match '(\A|/)readyroom_envoi\.(json|log|log\.1|verrou|ordres)\z')) { return $true }
    if ($r -match '\.tmp\z') { return $true }
    return $false
}

function Test-MajAttributsDisponibles {
    param($Entree)
    return ($null -ne $Entree.PSObject.Properties['ExternalAttributes'])
}

function Expand-MajRelease {
    param([byte[]]$Octets, [string]$Version, [string]$Dossier)
    # deplie l'archive dans $Dossier (vide d'abord) ; rend { Ok ; Code ; Detail ; Manifeste }. Rien n'est ecrit hors de $Dossier.
    $prefixe = 'ReadyRoom-Agent-' + $Version + '/'
    $zip = $null
    $ms = $null
    try {
        if ([System.IO.Directory]::Exists($Dossier)) { [System.IO.Directory]::Delete($Dossier, $true) }
        $null = [System.IO.Directory]::CreateDirectory($Dossier)
        $racine = [System.IO.Path]::GetFullPath($Dossier).TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
        $ms = New-Object System.IO.MemoryStream(, $Octets)
        try { $zip = New-Object System.IO.Compression.ZipArchive($ms, [System.IO.Compression.ZipArchiveMode]::Read) }
        catch { return (New-MajEchec 'archive' 'archive illisible') }
        $entrees = @($zip.Entries)
        if ($entrees.Count -gt $script:MajEntreesMax) { return (New-MajEchec 'archive' 'trop d entrees') }
        # un .NET Framework anterieur a 4.7.2 ne donne pas les attributs d'une entree : impossible de voir un lien, on refuse (echec ferme)
        if (($entrees.Count -gt 0) -and (-not (Test-MajAttributsDisponibles -Entree $entrees[0]))) { return (New-MajEchec 'dotnet' '.NET Framework 4.7.2 ou plus requis') }
        $vus = @{}
        $total = [int64]0
        # 1. tout est controle avant la moindre ecriture
        foreach ($e in $entrees) {
            $nom = [string]$e.FullName
            if (-not (Test-MajNomEntree -Nom $nom -Prefixe $prefixe)) { return (New-MajEchec 'archive' 'entree hors du dossier de la version, ou chemin refuse') }
            $attr = ([int64]$e.ExternalAttributes -band [int64]4294967295)
            if ((($attr -shr 16) -band 61440) -eq 40960) { return (New-MajEchec 'archive' 'lien dans l archive') }
            $rel = $nom.Substring($prefixe.Length)
            if ($rel.Length -eq 0) { continue }
            $estDossier = $rel.EndsWith('/')
            $rel = $rel.TrimEnd('/')
            if (Test-MajEntreeProtegee -Rel $rel) { return (New-MajEchec 'archive' 'entree protegee') }
            $cle = $rel.ToLowerInvariant()
            if ($vus.ContainsKey($cle)) { return (New-MajEchec 'archive' 'entree en double') }
            $vus[$cle] = $true
            if ($estDossier) { continue }
            if (($e.Length -gt $script:MajTailleMax) -or ($e.Length -lt 0)) { return (New-MajEchec 'taille' 'fichier trop gros dans l archive') }
            $total += $e.Length
            if ($total -gt $script:MajTailleDeplieeMax) { return (New-MajEchec 'taille' 'archive trop grosse une fois depliee') }
        }
        # 2. le depliage
        foreach ($e in $entrees) {
            $rel = ([string]$e.FullName).Substring($prefixe.Length)
            if (($rel.Length -eq 0) -or $rel.EndsWith('/')) { continue }
            $dest = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($Dossier, $rel.Replace('/', [string][System.IO.Path]::DirectorySeparatorChar)))
            if (-not $dest.StartsWith($racine, [System.StringComparison]::Ordinal)) { return (New-MajEchec 'archive' 'chemin hors du dossier de depliage') }
            $null = [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($dest))
            $src = $e.Open()
            try {
                $fs = New-Object System.IO.FileStream($dest, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
                try {
                    $tampon = New-Object byte[] 65536
                    $lu = [int64]0
                    while ($true) {
                        $k = $src.Read($tampon, 0, $tampon.Length)
                        if ($k -le 0) { break }
                        $lu += $k
                        if ($lu -gt $e.Length) { return (New-MajEchec 'archive' 'entree plus grande que son entete') }
                        $fs.Write($tampon, 0, $k)
                    }
                }
                finally { $fs.Dispose() }
            }
            finally { $src.Dispose() }
        }
        # 3. le manifeste
        $man = Read-MajManifeste -Chemin ([System.IO.Path]::Combine($Dossier, 'maj.json'))
        if (($null -eq $man) -or ($man.Version -ne $Version)) { return (New-MajEchec 'manifeste' 'maj.json absent ou d une autre version') }
        return [pscustomobject]@{ Ok = $true; Code = ''; Detail = ''; Manifeste = $man }
    }
    catch { return (New-MajEchec 'archive' ((Get-ErreurInterne -Ex $_.Exception).GetType().Name)) }
    finally {
        if ($null -ne $zip) { $zip.Dispose() }
        if ($null -ne $ms) { $ms.Dispose() }
    }
}

# ------------------------------------------------------------------ les instances ou l'agent est pose
function Get-InstancesAvecAgent {
    param([string]$Racine, [string]$DossierEnregistrements, [switch]$Strict)
    # les dossiers d'instance (<racine>\<instance>) qui ont Scripts\Hooks\readyroom_agent.lua : sous-dossiers directs de la racine Saved Games
    # (ni lien ni jonction, 32 au plus, ordre alphabetique) ; a defaut de racine, l'instance dont <instance>\Logs\ReadyRoom est " dossier ".
    # rend des { Nom ; Chemin }. Une racine illisible rend une liste vide ; avec $Strict (l'arret de la machine), elle leve.
    $res = New-Object System.Collections.ArrayList
    $dossiers = New-Object System.Collections.ArrayList
    if ([string]::IsNullOrEmpty($Racine) -and (-not [string]::IsNullOrEmpty($DossierEnregistrements))) {
        $m = [regex]::Match($DossierEnregistrements.TrimEnd('\', '/'), '^(?<inst>.+[\\/](?<nom>[^\\/]+))[\\/]Logs[\\/]ReadyRoom$', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
        if ($m.Success) { $null = $dossiers.Add([pscustomobject]@{ Nom = $m.Groups['nom'].Value; Chemin = $m.Groups['inst'].Value }) }
    }
    elseif (-not [string]::IsNullOrEmpty($Racine)) {
        try {
            $noms = New-Object System.Collections.ArrayList
            foreach ($sd in (New-Object System.IO.DirectoryInfo($Racine)).GetDirectories()) {
                if (($sd.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
                $null = $noms.Add($sd.Name)
            }
            $tries = @($noms | Sort-Object { $_.ToLowerInvariant() }, { $_ })
            if ($tries.Count -gt 32) { $tries = @($tries[0..31]) }
            foreach ($n in $tries) { $null = $dossiers.Add([pscustomobject]@{ Nom = $n; Chemin = [System.IO.Path]::Combine($Racine, $n) }) }
        }
        catch { if ($Strict) { throw } }
    }
    foreach ($d in $dossiers) {
        if ([System.IO.File]::Exists([System.IO.Path]::Combine($d.Chemin, 'Scripts', 'Hooks', 'readyroom_agent.lua'))) { $null = $res.Add($d) }
    }
    return @($res)
}

# ------------------------------------------------------------------ le dossier de l'etat du serveur (1.8.0) : retrait (envoi case decochee, desinstallation)
function Test-EtatLien {
    param([string]$Chemin)
    # vrai pour un lien ou une jonction, meme sans cible ; faux si rien n'est la ; vrai si on ne sait pas
    try { return (([System.IO.File]::GetAttributes($Chemin) -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) }
    catch {
        $e = $_.Exception
        while ($null -ne $e.InnerException) { $e = $e.InnerException }
        return (($e -isnot [System.IO.FileNotFoundException]) -and ($e -isnot [System.IO.DirectoryNotFoundException]))
    }
}

function Remove-EtatDossier {
    param([string]$Instance)
    # <instance>\Logs\ReadyRoom\etat : etat.txt, erreur.txt et api.txt (1.10.0), puis le dossier s'il est vide ; rien s'ils n'existent pas, rien a travers un lien ou une jonction
    $p = $Instance
    if (Test-EtatLien -Chemin $p) { return }
    foreach ($s in 'Logs', 'ReadyRoom', 'etat') {
        $p = [System.IO.Path]::Combine($p, $s)
        if (Test-EtatLien -Chemin $p) { return }
    }
    if (-not [System.IO.Directory]::Exists($p)) { return }
    foreach ($nom in 'etat.txt', 'erreur.txt', 'api.txt') {
        $f = [System.IO.Path]::Combine($p, $nom)
        if ([System.IO.File]::Exists($f)) { [System.IO.File]::Delete($f) }
    }
    if (@([System.IO.Directory]::GetFileSystemEntries($p)).Count -eq 0) { [System.IO.Directory]::Delete($p) }
}

# ------------------------------------------------------------------ le dossier des ordres de mission (1.11.0) : retrait (case decochee, desinstallation)
function Remove-CommandeDossier {
    param([string]$Instance)
    # <instance>\Logs\ReadyRoom\commande : ses fichiers, puis le dossier s'il est vide ; rien a travers un lien ou une jonction.
    # Les fichiers provisoires d'un depot (<instance>\Missions\ReadyRoom-*.rrdepot, 1.13.0) s'en vont aussi ; la corbeille reste.
    $m = [System.IO.Path]::Combine($Instance, 'Missions')
    if ((-not (Test-EtatLien -Chemin $Instance)) -and (-not (Test-EtatLien -Chemin $m)) -and [System.IO.Directory]::Exists($m)) {
        foreach ($f in [System.IO.Directory]::GetFiles($m, 'ReadyRoom-*.rrdepot')) {
            if ([System.IO.Path]::GetFileName($f) -cmatch '\AReadyRoom-[A-Za-z0-9-]{1,64}\.rrdepot\z') { try { [System.IO.File]::Delete($f) } catch { } }
        }
    }
    $p = $Instance
    if (Test-EtatLien -Chemin $p) { return }
    foreach ($s in 'Logs', 'ReadyRoom', 'commande') {
        $p = [System.IO.Path]::Combine($p, $s)
        if (Test-EtatLien -Chemin $p) { return }
    }
    if (-not [System.IO.Directory]::Exists($p)) { return }
    foreach ($f in [System.IO.Directory]::GetFiles($p)) {
        if ([System.IO.Path]::GetFileName($f) -ceq 'ferme.txt') { continue }
        try { [System.IO.File]::Delete($f) } catch { }          # un fichier tenu : le suivant, le dossier reste
    }
    # ferme.txt en dernier, et seulement quand il est seul : tant que le dossier garde autre chose, le hook n'y joue rien
    $ferme = [System.IO.Path]::Combine($p, 'ferme.txt')
    if ([System.IO.File]::Exists($ferme) -and (@([System.IO.Directory]::GetFileSystemEntries($p)).Count -eq 1)) {
        try { [System.IO.File]::Delete($ferme) } catch { }
    }
    if (@([System.IO.Directory]::GetFileSystemEntries($p)).Count -eq 0) { [System.IO.Directory]::Delete($p) }
}

function Test-MajOrdreEnCours {
    param($Instances)
    # un ordre de mission est en cours sur une instance : une mise a jour ne s'installe pas pendant ce temps. Un fichier de plus de 15 min n'est plus un ordre.
    foreach ($i in @($Instances)) {
        foreach ($nom in 'ordre.txt', 'prise.txt', 'pris.txt', 'pris.tenu', 'annule.txt') {
            try {
                $f = [System.IO.Path]::Combine([string]$i, 'Logs', 'ReadyRoom', 'commande', $nom)
                if ([System.IO.File]::Exists($f) -and (([DateTime]::UtcNow - [System.IO.File]::GetLastWriteTimeUtc($f)).TotalSeconds -lt 900)) { return $true }
            }
            catch { }
        }
    }
    return $false
}

# ------------------------------------------------------------------ la pose : le plan, la sauvegarde, l'application, le retour arriere
function New-MajOperation {
    param([string]$Zone, [string]$Role, [string]$Cible, [string]$Rel, $Octets, [bool]$Ecrit)
    # Zone : paquet | instance ; Role : paquet | noyau | chargeur | reglages ; Octets : le contenu a poser (ou $null : supprimer) ;
    # Ecrit : faux = copie de sauvegarde seulement
    return [pscustomobject]@{ Zone = $Zone; Role = $Role; Cible = $Cible; Rel = $Rel; Octets = $Octets; Ecrit = $Ecrit; Avant = $null; Existait = $false; Sauvegarde = $null }
}

function Test-OctetsEgaux {
    param($A, $B)
    if (($null -eq $A) -or ($null -eq $B)) { return $false }
    if ($A.Length -ne $B.Length) { return $false }
    return ([System.Convert]::ToBase64String([byte[]]$A) -ceq [System.Convert]::ToBase64String([byte[]]$B))
}

function Get-MajFichiersSource {
    param([string]$Source)
    # les fichiers du paquet source (chemins relatifs avec " / "), les scripts en cours d'execution puis maj.json en dernier
    $racine = [System.IO.Path]::GetFullPath($Source).TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
    $liste = New-Object System.Collections.ArrayList
    foreach ($f in (New-Object System.IO.DirectoryInfo($Source)).GetFiles('*', [System.IO.SearchOption]::AllDirectories)) {
        $rel = $f.FullName.Substring($racine.Length).Replace('\', '/')
        if (Test-MajEntreeProtegee -Rel $rel) { continue }
        $null = $liste.Add($rel)
    }
    $fin = @('envoi/readyroom_maj.ps1', 'envoi/readyroom_envoi.ps1', 'maj.json')
    $premiers = @($liste | Where-Object { $fin -notcontains $_ } | Sort-Object)
    $derniers = @($fin | Where-Object { $liste -contains $_ })
    return @($premiers + $derniers)
}

function New-MajPlanInstance {
    param([string]$Chemin, [string]$SrcHook, [string]$SrcNoyau, [string]$SrcReglages)
    # les operations d'UNE instance, et ce qui s'y passe (de quoi dire les lignes) : le noyau est remplace ; les reglages en place ne sont jamais
    # touches (absents, ceux du paquet, repris de l'agent 1.0.0 s'il y en avait un) ; le chargeur n'est ecrit que s'il manque ou si sa revision change.
    $inst = [pscustomobject]@{ Nom = ''; Chemin = $Chemin }
    $ag = Get-AgentInstance -Instance $inst
    $ops = New-Object System.Collections.ArrayList
    $octNoyau = [System.IO.File]::ReadAllBytes($SrcNoyau)
    $null = $ops.Add((New-MajOperation 'instance' 'noyau' $ag.Noyau '' $octNoyau $true))
    $faits = @{ Chemin = $Chemin; Noyau = $ag.Noyau; Hook = $ag.Hook; Reglages = $ag.Reglages; HookExistait = $ag.Existe; ChargeurAvant = $ag.Chargeur; VersionAvant = $ag.Version
        ReglagesGardes = $ag.ReglagesExiste; ReglagesCrees = $false; Reprises = @(); ChargeurEcrit = $false }
    if ($ag.ReglagesExiste) { $null = $ops.Add((New-MajOperation 'instance' 'reglages' $ag.Reglages '' $null $false)) }
    else {
        $anciens = $null
        if (($ag.Existe) -and ($null -eq $ag.Chargeur)) { $anciens = Get-ReglagesDepuisHook -Chemin $ag.Hook }
        $nr = New-TexteReglages -Modele ([System.IO.File]::ReadAllBytes($SrcReglages)) -Anciens $anciens
        $null = $ops.Add((New-MajOperation 'instance' 'reglages' $ag.Reglages '' ([byte[]]$nr.Octets) $true))
        $faits.ReglagesCrees = $true
        $faits.Reprises = @($nr.Reprises)
    }
    $vChargeurSource = Get-VersionChargeur -Chemin $SrcHook
    $ecrire = (-not $ag.Existe) -or ($null -eq $ag.Chargeur) -or ($ag.Chargeur -ne $vChargeurSource)
    $faits.ChargeurEcrit = $ecrire
    $octChargeur = $null
    if ($ecrire) { $octChargeur = [System.IO.File]::ReadAllBytes($SrcHook) }
    $null = $ops.Add((New-MajOperation 'instance' 'chargeur' $ag.Hook '' $octChargeur $ecrire))
    return [pscustomobject]@{ Operations = @($ops); Faits = $faits }
}

function Enter-MajVerrou {
    param([string]$Paquet)
    # rend le flux du verrou (a rendre a Exit-MajVerrou), ou $null si une autre installation tient le verrou. Un verrou de plus de 30 minutes est repris.
    $dossier = Get-MajDossier -Paquet $Paquet
    $null = [System.IO.Directory]::CreateDirectory($dossier)
    $f = [System.IO.Path]::Combine($dossier, 'verrou')
    for ($essai = 0; $essai -lt 2; $essai++) {
        try {
            $fs = New-Object System.IO.FileStream($f, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::Read)
            $o = (New-Object System.Text.UTF8Encoding($false)).GetBytes((Get-MajHeure) + "`n")
            $fs.Write($o, 0, $o.Length)
            $fs.Flush()
            return $fs
        }
        catch {
            $vieux = $false
            try {
                $fi = New-Object System.IO.FileInfo($f)
                if ($fi.Exists -and (([DateTime]::UtcNow - $fi.LastWriteTimeUtc).TotalMinutes -gt $script:MajVerrouMinutes)) { $vieux = $true }
            }
            catch { }
            if (-not $vieux) { return $null }
            Write-MajLog 'verrou de plus de 30 minutes : repris'
            try { [System.IO.File]::Delete($f) } catch { return $null }
        }
    }
    return $null
}

function Exit-MajVerrou {
    param([string]$Paquet, $Flux)
    if ($null -ne $Flux) { try { $Flux.Dispose() } catch { } }
    try { [System.IO.File]::Delete([System.IO.Path]::Combine((Get-MajDossier -Paquet $Paquet), 'verrou')) } catch { }
}

function Restore-MajDepuisSauvegarde {
    param($Faits, [string]$DirSauv)
    # rend ce qui a ete remplace (dans l'ordre inverse) depuis le dossier de sauvegarde ; rend le nombre de fichiers NON rendus
    $reste = 0
    for ($i = $Faits.Count - 1; $i -ge 0; $i--) {
        $op = $Faits[$i]
        try {
            if ($null -ne $op.Sauvegarde) {
                $o = [System.IO.File]::ReadAllBytes([System.IO.Path]::Combine($DirSauv, $op.Sauvegarde.Replace('/', [string][System.IO.Path]::DirectorySeparatorChar)))
                $deja = $false
                if ([System.IO.File]::Exists($op.Cible)) { $deja = Test-OctetsEgaux (Read-OctetsPartages -Chemin $op.Cible) $o }
                if (-not $deja) { Write-OctetsAtomique -Chemin $op.Cible -Octets $o }
            }
            elseif ([System.IO.File]::Exists($op.Cible)) { [System.IO.File]::Delete($op.Cible) }
        }
        catch { $reste++ }
    }
    return $reste
}

function Invoke-MajOperations {
    param([string]$Paquet, $Operations, [scriptblock]$ApresPose, [string]$VersionAvant, [bool]$SansPrecedente = $false)
    # Applique les operations. Avant le premier remplacement, la version en place est copiee dans maj\precedente\ (ecrite a cote, puis echangee :
    # l'ancienne precedente ne disparait qu'une fois la pose reussie). SansPrecedente : une precedente existe et reste telle quelle ; la sauvegarde
    # de cette pose va dans maj\reprise\, supprimee apres la pose. Le marqueur maj\encours est ecrit avant le premier remplacement et retire apres :
    # s'il subsiste, Invoke-MajReprise rend tout. Une erreur : tout ce qui a ete remplace est rendu depuis la sauvegarde.
    # rend { Ok ; Code ; Detail ; Changees (nombre de fichiers remplaces) }
    $ops = @($Operations)
    $dossier = Get-MajDossier -Paquet $Paquet
    $precedente = [System.IO.Path]::Combine($dossier, 'precedente')
    $nouv = [System.IO.Path]::Combine($dossier, 'precedente.nouv')
    $ancien = [System.IO.Path]::Combine($dossier, 'precedente.ancien')
    $reprise = [System.IO.Path]::Combine($dossier, 'reprise')
    $encours = [System.IO.Path]::Combine($dossier, 'encours')
    $dirSauv = $precedente
    $nomSauv = 'precedente'
    if ($SansPrecedente) { $dirSauv = $reprise; $nomSauv = 'reprise' }
    # 1. ce qui change vraiment
    $actifs = New-Object System.Collections.ArrayList
    foreach ($op in $ops) {
        $op.Avant = $null
        $op.Existait = [System.IO.File]::Exists($op.Cible)
        if ($op.Existait) {
            $op.Avant = Read-OctetsPartages -Chemin $op.Cible
            if ($null -eq $op.Avant) { return [pscustomobject]@{ Ok = $false; Code = 'pose'; Detail = (Get-MajTexteEchec 'pose'); Changees = 0 } }
        }
        if ($op.Ecrit) {
            if ($null -ne $op.Octets) { if ($op.Existait -and (Test-OctetsEgaux $op.Avant $op.Octets)) { $op.Ecrit = $false } }
            else { if (-not $op.Existait) { $op.Ecrit = $false } }
        }
        if ($op.Ecrit) { $null = $actifs.Add($op) }
    }
    if ($actifs.Count -eq 0) { return [pscustomobject]@{ Ok = $true; Code = ''; Detail = ''; Changees = 0 } }
    # 2. la sauvegarde, puis le marqueur
    try {
        if ([System.IO.Directory]::Exists($nouv)) { [System.IO.Directory]::Delete($nouv, $true) }
        if ([System.IO.Directory]::Exists($ancien)) { [System.IO.Directory]::Delete($ancien, $true) }
        if ([System.IO.Directory]::Exists($reprise)) { [System.IO.Directory]::Delete($reprise, $true) }
        $null = [System.IO.Directory]::CreateDirectory([System.IO.Path]::Combine($nouv, 'f'))
        $entrees = New-Object System.Collections.ArrayList
        $n = 0
        foreach ($op in $ops) {
            $n++
            $op.Sauvegarde = $null
            if ($op.Existait) {
                $op.Sauvegarde = ('f/' + $n.ToString('0000'))
                [System.IO.File]::WriteAllBytes([System.IO.Path]::Combine($nouv, 'f', $n.ToString('0000')), [byte[]]$op.Avant)
            }
            $null = $entrees.Add([ordered]@{ zone = $op.Zone; role = $op.Role; rel = $op.Rel; cible = $(if ($op.Zone -eq 'instance') { $op.Cible } else { '' }); ecrit = [bool]$op.Ecrit; sauvegarde = $(if ($null -ne $op.Sauvegarde) { $op.Sauvegarde } else { '' }) })
        }
        $man = [ordered]@{ version_avant = $VersionAvant; date = (Get-MajHeure); entrees = @($entrees) }
        [System.IO.File]::WriteAllText([System.IO.Path]::Combine($nouv, 'manifeste.json'), (ConvertTo-Json -InputObject $man -Depth 5), (New-Object System.Text.UTF8Encoding($false)))
        [System.IO.File]::WriteAllText($encours, (ConvertTo-Json -InputObject ([ordered]@{ dossier = $nomSauv; heure = (Get-MajHeure) }) -Compress), (New-Object System.Text.UTF8Encoding($false)))
        if ($SansPrecedente) { [System.IO.Directory]::Move($nouv, $reprise) }
        else {
            if ([System.IO.Directory]::Exists($precedente)) { [System.IO.Directory]::Move($precedente, $ancien) }
            [System.IO.Directory]::Move($nouv, $precedente)
        }
    }
    catch {
        try { if ([System.IO.Directory]::Exists($nouv)) { [System.IO.Directory]::Delete($nouv, $true) } } catch { }
        try { if ($SansPrecedente -and [System.IO.Directory]::Exists($reprise)) { [System.IO.Directory]::Delete($reprise, $true) } } catch { }
        try { if ((-not $SansPrecedente) -and (-not [System.IO.Directory]::Exists($precedente)) -and [System.IO.Directory]::Exists($ancien)) { [System.IO.Directory]::Move($ancien, $precedente) } } catch { }
        try { [System.IO.File]::Delete($encours) } catch { }
        Write-MajLog ('sauvegarde de la version en place impossible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name)
        return [pscustomobject]@{ Ok = $false; Code = 'pose'; Detail = (Get-MajTexteEchec 'pose'); Changees = 0 }
    }
    # 3. la pose
    $faits = New-Object System.Collections.ArrayList
    $erreur = $null
    try {
        foreach ($op in $actifs) {
            $null = $faits.Add($op)
            if ($null -ne $op.Octets) {
                $null = [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($op.Cible))
                Write-OctetsAtomique -Chemin $op.Cible -Octets ([byte[]]$op.Octets)
                $relu = Read-OctetsPartages -Chemin $op.Cible
                if (-not (Test-OctetsEgaux $relu $op.Octets)) { throw (New-Object System.IO.IOException('relecture differente')) }
            }
            else { [System.IO.File]::Delete($op.Cible) }
            Write-MajLog ('pose : ' + $op.Role + ' remplace')
        }
        if ($null -ne $ApresPose) { & $ApresPose }
    }
    catch { $erreur = $_ }
    if ($null -eq $erreur) {
        try {
            if ($SansPrecedente) { if ([System.IO.Directory]::Exists($reprise)) { [System.IO.Directory]::Delete($reprise, $true) } }
            elseif ([System.IO.Directory]::Exists($ancien)) { [System.IO.Directory]::Delete($ancien, $true) }
        }
        catch { }
        try { [System.IO.File]::Delete($encours) } catch { }
        return [pscustomobject]@{ Ok = $true; Code = ''; Detail = ''; Changees = $actifs.Count }
    }
    # 4. le retour arriere, depuis la sauvegarde
    Write-MajLog ('erreur en cours de pose (' + (Get-ErreurInterne -Ex $erreur.Exception).GetType().Name + ') : tout est rendu depuis la version precedente')
    $reste = Restore-MajDepuisSauvegarde -Faits $faits -DirSauv $dirSauv
    if ($reste -eq 0) {
        # rien n'a change : la precedente d'avant reprend sa place
        try {
            if ($SansPrecedente) { [System.IO.Directory]::Delete($reprise, $true) }
            elseif ([System.IO.Directory]::Exists($ancien)) {
                [System.IO.Directory]::Delete($precedente, $true)
                [System.IO.Directory]::Move($ancien, $precedente)
            }
            else { [System.IO.Directory]::Delete($precedente, $true) }
        }
        catch { }
        try { [System.IO.File]::Delete($encours) } catch { }
        return [pscustomobject]@{ Ok = $false; Code = 'pose'; Detail = (Get-MajTexteEchec 'pose'); Changees = 0 }
    }
    Write-MajLog ('retour arriere : ' + $reste + ' fichier(s) non rendus, la sauvegarde reste dans maj\' + $nomSauv + ' et le marqueur encours aussi')
    return [pscustomobject]@{ Ok = $false; Code = 'retour'; Detail = (Get-MajTexteEchec 'retour'); Changees = 0 }
}

function Test-MajSousRacine {
    param([string]$Chemin, $Racines)
    # vrai si le chemin est <racine>\<instance>\Scripts\<dossier>\<fichier> sous l'une des racines Saved Games connues
    try { $full = [System.IO.Path]::GetFullPath($Chemin) } catch { return $false }
    foreach ($r in @($Racines)) {
        if ([string]::IsNullOrEmpty([string]$r)) { continue }
        try { $rr = [System.IO.Path]::GetFullPath([string]$r).TrimEnd('\', '/') } catch { continue }
        if ($full.StartsWith($rr + [string][System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
            $reste = $full.Substring($rr.Length + 1).Split([char[]]@('\', '/'))
            if (($reste.Count -eq 4) -and ($reste[1] -ieq 'Scripts')) { return $true }
        }
    }
    return $false
}

function Get-MajOperationsDepuisPrecedente {
    param([string]$Paquet, [string]$Dossier, $Racines)
    # lit le manifeste d'un dossier de sauvegarde et le VALIDE entierement avant d'en tirer la moindre operation (retour arriere, reprise) :
    # sauvegarde de la forme f/NNNN et presente ; pour une instance, une cible qui finit par le chargeur ou le noyau (role coherent) et qui est
    # sous une racine Saved Games connue ; pour le paquet, un nom relatif admis et non protege. Une entree hors forme : tout est refuse.
    # rend { Ok ; Detail ; Operations } (les seules entrees a remettre : celles qui ont ete remplacees, jamais les reglages)
    $refus = { param($d) return [pscustomobject]@{ Ok = $false; Detail = $d; Operations = @() } }
    $fm = [System.IO.Path]::Combine($Dossier, 'manifeste.json')
    try { $man = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($fm, (New-Object System.Text.UTF8Encoding($false)))) }
    catch { return (& $refus 'manifeste illisible') }
    if (($null -eq $man) -or ($man -isnot [System.Management.Automation.PSCustomObject]) -or ($null -eq $man.PSObject.Properties['entrees'])) { return (& $refus 'manifeste hors forme') }
    $sep = [string][System.IO.Path]::DirectorySeparatorChar
    $ops = New-Object System.Collections.ArrayList
    $racinePaquet = [System.IO.Path]::GetFullPath($Paquet).TrimEnd('\', '/') + $sep
    foreach ($e in @($man.entrees)) {
        if (($null -eq $e) -or ($e -isnot [System.Management.Automation.PSCustomObject])) { return (& $refus 'entree hors forme') }
        $v = @{}
        foreach ($cle in 'zone', 'role', 'rel', 'cible', 'sauvegarde') {
            $pp = $e.PSObject.Properties[$cle]
            if (($null -eq $pp) -or ($pp.Value -isnot [string])) { return (& $refus ('entree : ' + $cle + ' hors forme')) }
            $v[$cle] = [string]$pp.Value
        }
        $pe = $e.PSObject.Properties['ecrit']
        if (($null -eq $pe) -or ($pe.Value -isnot [bool])) { return (& $refus 'entree : ecrit hors forme') }
        if (($v['zone'] -cne 'paquet') -and ($v['zone'] -cne 'instance')) { return (& $refus 'entree : zone inconnue') }
        if (@('paquet', 'noyau', 'chargeur', 'reglages') -cnotcontains $v['role']) { return (& $refus 'entree : role inconnu') }
        if (($v['sauvegarde'] -ne '') -and ($v['sauvegarde'] -cnotmatch '\Af/[0-9]{4}\z')) { return (& $refus 'entree : sauvegarde hors forme') }
        $fichierSauv = $null
        if ($v['sauvegarde'] -ne '') {
            $fichierSauv = [System.IO.Path]::Combine($Dossier, 'f', $v['sauvegarde'].Substring(2))
            if (-not [System.IO.File]::Exists($fichierSauv)) { return (& $refus 'entree : fichier de sauvegarde absent') }
        }
        $cible = ''
        if ($v['zone'] -ceq 'instance') {
            if ($v['rel'] -ne '') { return (& $refus 'entree : rel inattendu pour une instance') }
            $c = $v['cible'].Replace('\', '/')
            if ($c -match '(\A|/)\.\.(/|\z)') { return (& $refus 'entree : cible avec ..') }
            $fin = ''
            if ($v['role'] -ceq 'chargeur') { $fin = '/scripts/hooks/readyroom_agent.lua' }
            elseif ($v['role'] -ceq 'noyau') { $fin = '/scripts/readyroom/readyroom_agent_noyau.lua' }
            elseif ($v['role'] -ceq 'reglages') { $fin = '/scripts/readyroom/readyroom_agent_reglages.lua' }
            else { return (& $refus 'entree : role incoherent avec la zone') }
            if (-not $c.ToLowerInvariant().EndsWith($fin, [System.StringComparison]::Ordinal)) { return (& $refus 'entree : cible incoherente avec le role') }
            if (-not (Test-MajSousRacine -Chemin $v['cible'] -Racines $Racines)) { return (& $refus 'entree : cible hors des dossiers Saved Games connus') }
            $cible = $v['cible']
        }
        else {
            if ($v['role'] -cne 'paquet') { return (& $refus 'entree : role incoherent avec la zone') }
            if ($v['cible'] -ne '') { return (& $refus 'entree : cible inattendue pour le paquet') }
            $rel = $v['rel']
            if (($rel.Length -eq 0) -or $rel.EndsWith('/') -or (-not (Test-MajNomEntree -Nom ('x/' + $rel) -Prefixe 'x/')) -or (Test-MajEntreeProtegee -Rel $rel)) { return (& $refus 'entree : nom de fichier refuse') }
            $cible = [System.IO.Path]::Combine($Paquet, $rel.Replace('/', $sep))
            if (-not ([System.IO.Path]::GetFullPath($cible)).StartsWith($racinePaquet, [System.StringComparison]::OrdinalIgnoreCase)) { return (& $refus 'entree : chemin hors du paquet') }
        }
        if (($v['role'] -ceq 'reglages') -or (-not [bool]$pe.Value)) { continue }
        $octets = $null
        if ($null -ne $fichierSauv) { $octets = [System.IO.File]::ReadAllBytes($fichierSauv) }
        $null = $ops.Add((New-MajOperation $v['zone'] $v['role'] $cible $v['rel'] $octets $true))
    }
    $scripts = @('envoi/readyroom_maj.ps1', 'envoi/readyroom_envoi.ps1', 'maj.json')
    $ordre = @($ops | Where-Object { $scripts -cnotcontains $_.Rel }) + @($ops | Where-Object { $scripts -ccontains $_.Rel })
    return [pscustomobject]@{ Ok = $true; Detail = ''; Operations = @($ordre) }
}

function Get-MajRacines {
    param([string]$RacineSavedGames, [string]$Dossier)
    # les racines Saved Games que l'envoi connait : celle de la configuration, sinon le parent de l'instance de " dossier "
    if (-not [string]::IsNullOrEmpty($RacineSavedGames)) { return @($RacineSavedGames) }
    if ([string]::IsNullOrEmpty($Dossier)) { return @() }
    $m = [regex]::Match($Dossier.TrimEnd('\', '/'), '^(?<racine>.+)[\\/][^\\/]+[\\/]Logs[\\/]ReadyRoom$', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    if ($m.Success) { return @($m.Groups['racine'].Value) }
    return @()
}

function Invoke-MajReprise {
    param([string]$Paquet, $Racines)
    # un marqueur maj\encours qui subsiste : une pose a ete interrompue. Sous le verrou (s'il est tenu, une installation tourne : rien), tout ce qui
    # avait ete remplace est rendu depuis la sauvegarde. rend $null (rien a faire), ou { Ok ; Code ; Detail }
    $dossier = Get-MajDossier -Paquet $Paquet
    $marq = [System.IO.Path]::Combine($dossier, 'encours')
    if (-not [System.IO.File]::Exists($marq)) { return $null }
    $flux = Enter-MajVerrou -Paquet $Paquet
    if ($null -eq $flux) { return $null }
    try {
        if (-not [System.IO.File]::Exists($marq)) { return $null }
        $nom = 'precedente'
        try {
            $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($marq, (New-Object System.Text.UTF8Encoding($false))))
            $pd = $o.PSObject.Properties['dossier']
            if (($null -ne $pd) -and ($pd.Value -is [string]) -and ($pd.Value -ceq 'reprise')) { $nom = 'reprise' }
        }
        catch { }
        $dir = [System.IO.Path]::Combine($dossier, $nom)
        Write-MajLog 'pose interrompue trouvee : tout est rendu depuis la version precedente'
        $v = Get-MajOperationsDepuisPrecedente -Paquet $Paquet -Dossier $dir -Racines $Racines
        if (-not $v.Ok) {
            Write-MajLog ('reprise impossible : ' + $v.Detail)
            try { [System.IO.File]::Delete($marq) } catch { }
            return [pscustomobject]@{ Ok = $false; Code = 'precedente'; Detail = (Get-MajTexteEchec 'precedente') }
        }
        $reste = 0
        $ops = @($v.Operations)
        for ($i = $ops.Count - 1; $i -ge 0; $i--) {
            $op = $ops[$i]
            try {
                if ($null -ne $op.Octets) {
                    $deja = $false
                    if ([System.IO.File]::Exists($op.Cible)) { $deja = Test-OctetsEgaux (Read-OctetsPartages -Chemin $op.Cible) $op.Octets }
                    if (-not $deja) {
                        $null = [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($op.Cible))
                        Write-OctetsAtomique -Chemin $op.Cible -Octets ([byte[]]$op.Octets)
                    }
                }
                elseif ([System.IO.File]::Exists($op.Cible)) { [System.IO.File]::Delete($op.Cible) }
            }
            catch { $reste++ }
        }
        if ($reste -gt 0) {
            Write-MajLog ('reprise : ' + $reste + ' fichier(s) non rendus, le marqueur reste')
            return [pscustomobject]@{ Ok = $false; Code = 'retour'; Detail = (Get-MajTexteEchec 'retour') }
        }
        $ancien = [System.IO.Path]::Combine($dossier, 'precedente.ancien')
        try {
            if ($nom -ceq 'reprise') { [System.IO.Directory]::Delete($dir, $true) }
            elseif ([System.IO.Directory]::Exists($ancien)) { [System.IO.Directory]::Delete($dir, $true); [System.IO.Directory]::Move($ancien, $dir) }
            else { [System.IO.Directory]::Delete($dir, $true) }
        }
        catch { }
        try { [System.IO.File]::Delete($marq) } catch { }
        return [pscustomobject]@{ Ok = $true; Code = 'interrompue'; Detail = (Get-MajTexteEchec 'interrompue') }
    }
    catch {
        Write-MajLog ('reprise impossible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name)
        return [pscustomobject]@{ Ok = $false; Code = 'pose'; Detail = (Get-MajTexteEchec 'pose') }
    }
    finally { Exit-MajVerrou -Paquet $Paquet -Flux $flux }
}

function Invoke-PoseAgent {
    param([string]$Paquet, [string]$Source, $Instances, [bool]$RemplacerPaquet, [scriptblock]$ApresPose, [string]$VersionAvant, [bool]$VerrouTenu = $false)
    # LE chemin de pose : le paquet source (Source) est pose dans les instances (liste de dossiers d'instance) et, si RemplacerPaquet, dans le
    # paquet en place. Sous verrou (VerrouTenu : l'appelant le tient deja). Sans RemplacerPaquet (" Installer ou mettre a jour ") : une precedente
    # qui existe n'est pas touchee ; sinon elle sauvegarde aussi les fichiers du paquet.
    # rend { Ok ; Code ; Detail ; Instances (les faits de chaque instance) ; Changees ; Verrou }
    $vide = [pscustomobject]@{ Ok = $false; Code = ''; Detail = ''; Instances = @(); Changees = 0; Verrou = $false }
    $srcHook = [System.IO.Path]::Combine($Source, 'readyroom_agent.lua')
    $srcNoyau = [System.IO.Path]::Combine($Source, 'readyroom_agent_noyau.lua')
    $srcReglages = [System.IO.Path]::Combine($Source, 'readyroom_agent_reglages.lua')
    foreach ($f in $srcHook, $srcNoyau, $srcReglages) {
        if (-not [System.IO.File]::Exists($f)) { $vide.Code = 'paquet'; $vide.Detail = (Get-MajTexteEchec 'paquet'); return $vide }
    }
    $flux = $null
    if (-not $VerrouTenu) {
        $flux = Enter-MajVerrou -Paquet $Paquet
        if ($null -eq $flux) { $vide.Code = 'verrou'; $vide.Detail = (Get-MajTexteEchec 'verrou'); $vide.Verrou = $true; return $vide }
    }
    try {
        $ops = New-Object System.Collections.ArrayList
        $faitsInst = New-Object System.Collections.ArrayList
        foreach ($chemin in @($Instances)) {
            $plan = New-MajPlanInstance -Chemin $chemin -SrcHook $srcHook -SrcNoyau $srcNoyau -SrcReglages $srcReglages
            foreach ($op in $plan.Operations) { $null = $ops.Add($op) }
            $null = $faitsInst.Add($plan.Faits)
        }
        $sans = $false
        $sep = [string][System.IO.Path]::DirectorySeparatorChar
        if ($RemplacerPaquet) {
            $racineSource = [System.IO.Path]::GetFullPath($Source).TrimEnd('\', '/')
            foreach ($rel in (Get-MajFichiersSource -Source $Source)) {
                $o = [System.IO.File]::ReadAllBytes([System.IO.Path]::Combine($racineSource, $rel.Replace('/', $sep)))
                $null = $ops.Add((New-MajOperation 'paquet' 'paquet' ([System.IO.Path]::Combine($Paquet, $rel.Replace('/', $sep))) $rel $o $true))
            }
        }
        elseif ([System.IO.File]::Exists([System.IO.Path]::Combine((Get-MajDossier -Paquet $Paquet), 'precedente', 'manifeste.json'))) { $sans = $true }
        else {
            # pas de precedente : celle-ci garde aussi les fichiers du paquet tels qu'ils sont (copie seulement, rien n'y est ecrit)
            $racineSource = [System.IO.Path]::GetFullPath($Source).TrimEnd('\', '/')
            foreach ($rel in (Get-MajFichiersSource -Source $Source)) {
                $null = $ops.Add((New-MajOperation 'paquet' 'paquet' ([System.IO.Path]::Combine($Paquet, $rel.Replace('/', $sep))) $rel $null $false))
            }
        }
        $r = Invoke-MajOperations -Paquet $Paquet -Operations @($ops) -ApresPose $ApresPose -VersionAvant $VersionAvant -SansPrecedente $sans
        return [pscustomobject]@{ Ok = $r.Ok; Code = $r.Code; Detail = $r.Detail; Instances = @($faitsInst); Changees = $r.Changees; Verrou = $false }
    }
    catch {
        Write-MajLog ('pose impossible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name)
        $vide.Code = 'pose'
        $vide.Detail = (Get-MajTexteEchec 'pose')
        return $vide
    }
    finally { if ($null -ne $flux) { Exit-MajVerrou -Paquet $Paquet -Flux $flux } }
}

function Invoke-MajRetour {
    param([string]$Paquet, [scriptblock]$ApresPose, $Racines)
    # " Revenir a la version precedente " : rend maj\precedente\ (noyau et chargeur des instances, fichiers du paquet ; jamais les reglages), sous
    # le meme verrou et avec les memes garde-fous ; la version quittee devient la precedente. Racines : les dossiers Saved Games que l'assistant
    # reconnait ; une entree du manifeste hors forme : tout est refuse, rien n'est ecrit. rend { Ok ; Code ; Detail ; Verrou }
    $precedente = [System.IO.Path]::Combine((Get-MajDossier -Paquet $Paquet), 'precedente')
    $fm = [System.IO.Path]::Combine($precedente, 'manifeste.json')
    $vide = [pscustomobject]@{ Ok = $false; Code = 'aucune'; Detail = (Get-MajTexteEchec 'aucune'); Verrou = $false }
    if (-not [System.IO.File]::Exists($fm)) { return $vide }
    $flux = Enter-MajVerrou -Paquet $Paquet
    if ($null -eq $flux) { $vide.Code = 'verrou'; $vide.Detail = (Get-MajTexteEchec 'verrou'); $vide.Verrou = $true; return $vide }
    try {
        $v = Get-MajOperationsDepuisPrecedente -Paquet $Paquet -Dossier $precedente -Racines $Racines
        if (-not $v.Ok) {
            Write-MajLog ('retour refuse : ' + $v.Detail)
            return [pscustomobject]@{ Ok = $false; Code = 'precedente'; Detail = (Get-MajTexteEchec 'precedente'); Verrou = $false }
        }
        $ops = New-Object System.Collections.ArrayList
        foreach ($o in @($v.Operations)) {
            # une instance retiree depuis : son dossier Scripts n'existe plus, on la laisse
            if (($o.Zone -ceq 'instance') -and (-not [System.IO.Directory]::Exists([System.IO.Path]::GetDirectoryName([System.IO.Path]::GetDirectoryName($o.Cible))))) { continue }
            $null = $ops.Add($o)
        }
        $vAvant = ''
        $mi = Read-MajManifeste -Chemin ([System.IO.Path]::Combine($Paquet, 'maj.json'))
        if ($null -ne $mi) { $vAvant = $mi.Version }
        $r = Invoke-MajOperations -Paquet $Paquet -Operations @($ops) -ApresPose $ApresPose -VersionAvant $vAvant
        return [pscustomobject]@{ Ok = $r.Ok; Code = $r.Code; Detail = $r.Detail; Verrou = $false }
    }
    catch {
        Write-MajLog ('retour impossible : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name)
        return [pscustomobject]@{ Ok = $false; Code = 'pose'; Detail = (Get-MajTexteEchec 'pose'); Verrou = $false }
    }
    finally { Exit-MajVerrou -Paquet $Paquet -Flux $flux }
}

# ------------------------------------------------------------------ installer une version designee (M5 a M8)
function Invoke-MajInstallation {
    param([string]$Paquet, [string]$Version, [string]$Sha256, $Instances, [bool]$AutoriserTache, [scriptblock]$ApresPose)
    # telecharger, verifier le SHA-256 AVANT d'ouvrir, prendre le verrou, ouvrir, garde-fou de la tache, poser (le verrou est tenu jusqu'a la fin de la pose).
    # Refuse une version qui n'est pas plus recente que l'installee (le retour arriere a son propre chemin).
    # rend { Etat = installee | echec | manuelle | ignoree ; Code ; Detail ; ChargeurChange ; Instances }
    $res = [pscustomobject]@{ Etat = 'echec'; Code = ''; Detail = ''; ChargeurChange = $false; Instances = @() }
    $installee = Read-MajManifeste -Chemin ([System.IO.Path]::Combine($Paquet, 'maj.json'))
    if ($null -eq $installee) { $res.Code = 'manifeste'; $res.Detail = 'maj.json du paquet absent'; return $res }
    $vNeuve = ConvertFrom-VersionRelease -Texte $Version
    if (($null -eq $vNeuve) -or ($vNeuve.CompareTo($installee.Objet) -le 0)) {
        Write-MajLog ('refus : ' + $Version + ' n est pas plus recente que ' + $installee.Version)
        $res.Code = 'ancienne'
        $res.Detail = (Get-MajTexteEchec 'ancienne')
        return $res
    }
    Write-MajLog ('installation de ' + $Version + ' : telechargement')
    $dl = Get-MajRelease -Version $Version
    if (-not $dl.Ok) {
        Write-MajLog ('echec : ' + $dl.Detail)
        $res.Code = $dl.Code
        $res.Detail = (Get-MajTexteEchec $dl.Code)
        return $res
    }
    Write-MajLog ('archive recue (' + $dl.Octets.Length + ' octets) : verification du SHA-256')
    if ((Get-MajSha256 -Octets $dl.Octets) -ne $Sha256) {
        Write-MajLog 'echec : le SHA-256 de l archive differe de celui de la Ready Room, rien n est ouvert'
        $res.Code = 'sha'
        $res.Detail = (Get-MajTexteEchec 'sha')
        return $res
    }
    $flux = Enter-MajVerrou -Paquet $Paquet
    if ($null -eq $flux) {
        Write-MajLog 'une autre installation est en cours : celle-ci n agit pas'
        $res.Etat = 'ignoree'
        $res.Code = 'verrou'
        $res.Detail = (Get-MajTexteEchec 'verrou')
        return $res
    }
    try {
        $neuve = [System.IO.Path]::Combine((Get-MajDossier -Paquet $Paquet), 'neuve')
        Write-MajLog 'ouverture de l archive'
        $ex = Expand-MajRelease -Octets $dl.Octets -Version $Version -Dossier $neuve
        if (-not $ex.Ok) {
            Write-MajLog ('echec : ' + $ex.Detail)
            $res.Code = $ex.Code
            $res.Detail = (Get-MajTexteEchec $ex.Code)
            return $res
        }
        if (($ex.Manifeste.Tache -ne $installee.Tache) -and (-not $AutoriserTache)) {
            Write-MajLog 'la tache planifiee change dans cette version : rien n est installe, a faire depuis l assistant'
            $res.Etat = 'manuelle'
            $res.Code = 'tache'
            $res.Detail = (Get-MajTexteEchec 'tache')
            return $res
        }
        Write-MajLog ('pose de ' + $Version)
        $pose = Invoke-PoseAgent -Paquet $Paquet -Source $neuve -Instances $Instances -RemplacerPaquet $true -ApresPose $ApresPose -VersionAvant $installee.Version -VerrouTenu $true
        $res.Instances = @($pose.Instances)
        if (-not $pose.Ok) {
            Write-MajLog ('echec : ' + $pose.Detail)
            $res.Code = $pose.Code
            $res.Detail = $pose.Detail
            return $res
        }
        foreach ($f in $pose.Instances) { if ($f.ChargeurEcrit) { $res.ChargeurChange = $true } }
        $res.Etat = 'installee'
        Write-MajLog ('installee : ' + $Version + $(if ($res.ChargeurChange) { ' (le chargeur change : au prochain demarrage de DCS)' } else { ' (le noyau neuf sert des la mission suivante)' }))
        return $res
    }
    finally { Exit-MajVerrou -Paquet $Paquet -Flux $flux }
}

# ------------------------------------------------------------------ l'entree de l'envoi : a la fin d'une passe
function Invoke-MajSurPasse {
    param($Cfg, [string]$Paquet, [bool]$ApresEnvoi)
    # $Cfg : Adresse, Jeton, Dossier, SavedGames, MajMode, MajPilotage, et RacineSavedGames (texte, peut etre vide)
    # M3 : au plus un appel par heure, et apres toute passe qui a poste un .rrlog. Tout ce qui n'est pas un 200 conforme : rien, une ligne, etat inchange.
    $manif = Read-MajManifeste -Chemin ([System.IO.Path]::Combine($Paquet, 'maj.json'))
    if ($null -eq $manif) {
        if ([System.IO.File]::Exists([System.IO.Path]::Combine($Paquet, 'maj.json'))) { Write-MajLog 'maj.json illisible : pas de mise a jour' }
        return
    }
    # une pose interrompue (marqueur maj\encours) : tout est rendu depuis la precedente, etat echec " pose interrompue "
    $rec = Invoke-MajReprise -Paquet $Paquet -Racines (Get-MajRacines -RacineSavedGames $Cfg.RacineSavedGames -Dossier $Cfg.Dossier)
    if ($null -ne $rec) {
        Save-MajEtat -Paquet $Paquet -Changes @{ etat = 'echec'; code = $rec.Code; detail = $rec.Detail; heure = (Get-MajHeure) }
        Write-MajLog ('pose interrompue : ' + $rec.Detail)
        return      # l'etat reste visible (assistant) ; le prochain appel le dit a la Ready Room
    }
    $etat = Read-MajEtat -Paquet $Paquet
    if ((-not $ApresEnvoi) -and ($null -ne $etat) -and ($etat.dernier_appel.Length -gt 0)) {
        $t = [DateTime]::MinValue
        if ([DateTime]::TryParse($etat.dernier_appel, [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::AdjustToUniversal -bor [System.Globalization.DateTimeStyles]::AssumeUniversal, [ref]$t)) {
            $ecoule = ([DateTime]::UtcNow - $t).TotalSeconds
            if (($ecoule -ge 0) -and ($ecoule -lt $script:MajIntervalleAppelS)) { return }
        }
    }
    $adresse = Get-MajAdresseVersion -AdresseRrlog $Cfg.Adresse
    if ($null -eq $adresse) { Write-MajLog 'adresse sans /rrlog final : pas d appel de version'; return }
    $etatTxt = 'a-jour'
    $detail = ''
    if (($null -ne $etat) -and ($etat.etat.Length -gt 0)) {
        $etatTxt = $etat.etat
        if ($script:MajEtatsValides -cnotcontains $etatTxt) { $etatTxt = 'a-jour' }
        if (($etatTxt -eq 'echec') -or ($etatTxt -eq 'manuelle')) { $detail = $etat.detail }
    }
    $entetes = [ordered]@{
        'X-RR-Agent-Version'   = $manif.Version
        'X-RR-Agent-Mode'      = $Cfg.MajMode
        'X-RR-Agent-Pilotage'  = $(if ($Cfg.MajPilotage) { '1' } else { '0' })
        'X-RR-Agent-Etat'      = $etatTxt
    }
    if ($detail.Length -gt 0) {
        $d = ($detail -replace '[^\x20-\x7E]', '?')
        if ($d.Length -gt 200) { $d = $d.Substring(0, 200) }
        $entetes['X-RR-Agent-Detail'] = $d
    }
    Write-MajLog ('appel de la version (installee ' + $manif.Version + ', mode ' + $Cfg.MajMode + ', pilotage ' + $(if ($Cfg.MajPilotage) { 'oui' } else { 'non' }) + ', etat ' + $etatTxt + ')')
    $rep = Invoke-MajAppel -Adresse $adresse -Jeton $Cfg.Jeton -Entetes $entetes
    $maintenantIso = Get-MajHeure
    if ($rep.Code -eq 0) {
        Save-MajEtat -Paquet $Paquet -Changes @{ dernier_appel = $maintenantIso }
        Write-MajLog ('appel sans reponse (' + $rep.Erreur + ') : rien, etat inchange')
        return
    }
    if ($rep.Code -ne 200) {
        $ch = @{ dernier_appel = $maintenantIso }
        if ($rep.Code -eq 404) { $ch['appel'] = '404' }
        Save-MajEtat -Paquet $Paquet -Changes $ch
        Write-MajLog ('reponse ' + $rep.Code + ' : rien, etat inchange')
        return
    }
    if ($null -eq $rep.Reponse) {
        Save-MajEtat -Paquet $Paquet -Changes @{ dernier_appel = $maintenantIso }
        Write-MajLog ('reponse 200 hors forme' + $(if ($rep.Erreur.Length -gt 0) { ' (' + $rep.Erreur + ')' } else { '' }) + ' : rien, etat inchange')
        return
    }
    $r = $rep.Reponse
    $dec = Get-MajDecision -Installee $manif.Objet -Reponse $r -ModeLocal $Cfg.MajMode -Pilotage $Cfg.MajPilotage -EtatPrecedent $etat
    $ch = @{ dernier_appel = $maintenantIso; appel = 'ok'; heure = $maintenantIso
        designee_version = $(if ($null -ne $r.Version) { $r.Version } else { '' }); designee_sha256 = $(if ($null -ne $r.Sha256) { $r.Sha256 } else { '' })
        designee_mode = $(if ($null -ne $r.Mode) { $r.Mode } else { '' }); designee_maintenant = [bool]$r.Maintenant }
    switch ($dec.Action) {
        'a-jour' {
            $ch['etat'] = 'a-jour'; $ch['code'] = ''; $ch['detail'] = ''
            Save-MajEtat -Paquet $Paquet -Changes $ch
            Write-MajLog ('a jour (' + $dec.Raison + ')')
        }
        'disponible' {
            $ch['etat'] = 'disponible'; $ch['code'] = ''; $ch['detail'] = ''
            if ($dec.Raison -eq 'retour voulu') { $ch['code'] = 'retour' }
            Save-MajEtat -Paquet $Paquet -Changes $ch
            Write-MajLog ('mise a jour disponible : ' + $r.Version + ' (mode ' + $dec.Mode + ' : rien n est installe)')
        }
        'garder' {
            # l'etat precedent (echec ou manuelle) reste ; seule la designation est relue
            $ch.Remove('heure')
            Save-MajEtat -Paquet $Paquet -Changes $ch
            Write-MajLog ('rien de nouveau pour ' + $r.Version + ' (' + $dec.Raison + ')')
        }
        'installer' {
            Write-MajLog ('version designee : ' + $r.Version + ' (' + $dec.Raison + ')')
            $instances = @(Get-InstancesAvecAgent -Racine $Cfg.RacineSavedGames -DossierEnregistrements $Cfg.Dossier | ForEach-Object { $_.Chemin })
            if (Test-MajOrdreEnCours -Instances $instances) {
                Write-MajLog 'mise a jour reportee : un ordre de mission est en cours'
                # l'appel reste du : la passe suivante le refait sans attendre une heure
                $ch['etat'] = 'disponible'; $ch['code'] = ''; $ch['detail'] = ''
                $ch['dernier_appel'] = [DateTime]::UtcNow.AddSeconds(-$script:MajIntervalleAppelS).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
                Save-MajEtat -Paquet $Paquet -Changes $ch
                return
            }
            $inst = Invoke-MajInstallation -Paquet $Paquet -Version $r.Version -Sha256 $r.Sha256 -Instances $instances -AutoriserTache $false -ApresPose $null
            if ($inst.Etat -eq 'ignoree') { Save-MajEtat -Paquet $Paquet -Changes @{ dernier_appel = $maintenantIso }; return }
            $ch['etat'] = $inst.Etat; $ch['code'] = $inst.Code; $ch['detail'] = $inst.Detail; $ch['heure'] = (Get-MajHeure)
            if ($inst.Etat -eq 'installee') { $ch['heure_install'] = (Get-MajHeure); $ch['chargeur_en_attente'] = [bool]$inst.ChargeurChange }
            Save-MajEtat -Paquet $Paquet -Changes $ch
        }
    }
}
