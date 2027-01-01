<#
readyroom_depot.ps1 -- v1.14.0 -- 31 decembre 2026
Le depot et la suppression de missions (1.13.0) : la Ready Room depose un .miz dans le dossier Missions de l'instance et l'ajoute a la liste du serveur, ou
retire une mission de la liste et met son fichier a la corbeille. Charge par '.' (dot-source) par readyroom_pilotage.ps1 ; ne s'execute pas seul.

L'agent telecharge le fichier (GET .../missions/fichiers/<id de l'ordre>, meme jeton, meme origine, aucune redirection suivie), dans un fil a part : le canal
continue de prendre et de rendre les ordres. Il ecrit d'abord <Missions>\ReadyRoom-<id>.rrdepot, verifie la taille, la somme et que c'est une mission, puis le
pose ; le hook seul touche a la liste de DCS (ordres mission-ajouter et mission-retirer, chemins.txt). Un fichier n'est remplace ou range que sur la demande
d'un ordre, jamais pendant que sa mission tourne ; ce qui est remplace ou supprime va dans Missions\ReadyRoom-corbeille, 30 jours.

commande\depot.txt, une ligne par ordre en cours (RRDEPOT 1 id type etat essais debut instant nom octets sha256 remplacer chemin extra statut detail fin).
DCS n'ecrit jamais sa liste : le hook note ses changements dans commande\liste.txt et les refait a chaque lancement (lui seul l'ecrit). L'agent lui dit par
commande\parti.txt les fichiers partis a la corbeille. serverSettings.lua n'est jamais ecrit.

Etats d'un depot : attente (a telecharger), recu (verifie, a poser), meme (le meme contenu est deja la), remplacer (remplacement commence), ajout (le hook a
l'ordre). D'une suppression : retrait (le hook a l'ordre), ranger (retiree, le fichier part). Le suivi est ecrit avant depot.txt, depot.txt avant ordre.txt ;
un resultat s'ecrit au suivi avant que la ligne ne parte : un passage coupe a n'importe quel pas se conclut au suivant, sans rien rejouer.

Ni chemin, ni nom de fichier, ni jeton au journal : l'identifiant, le type, le statut.

Windows PowerShell 5.1 et PowerShell 7, sans module. ASCII pur.
#>

# ------------------------------------------------------------------ les constantes
$script:DepTailleMax = 104857600          # 100 Mio
$script:DepEssais = 3                     # les telechargements d'un meme fichier
$script:DepTotalS = 900                   # 15 min en tout, puis " echec "
$script:DepResteMinS = 60                 # pas de telechargement commence a moins de 60 s de la fin du canal
$script:DepSansOctetS = 30                # 30 s sans un octet : coupe
$script:DepPlaceFacteur = 2               # la place libre demandee : deux fois le fichier
$script:DepCorbeilleJours = 30
$script:DepNoyau = New-Object System.Version(1, 13, 0)          # le premier noyau qui sait ajouter et retirer
$script:DepCorbeille = 'ReadyRoom-corbeille'
$script:DepTypes = @('mission-deposer', 'mission-supprimer')

$script:DepCours = $null                  # le telechargement en cours (un a la fois, toutes instances)
$script:DepTentes = @{}                   # les ordres deja essayes dans ce passage

# ------------------------------------------------------------------ les textes
function Get-DepTexte {
    param([string]$Cle)
    $e = [string][char]0xE9
    switch ($Cle) {
        'telechargement' { return ('t' + $e + 'l' + $e + 'chargement') }
        'ajoutee' { return ('mission ajout' + $e + 'e') }
        'remplacee' { return ('mission remplac' + $e + 'e') }
        'supprimee' { return ('mission supprim' + $e + 'e') }
        'gardee' { return ('retir' + $e + 'e de la liste, fichier gard' + $e) }
        'existe' { return ('existe d' + $e + 'j' + [string][char]0xE0) }
        'bot' { return ('mission g' + $e + 'r' + $e + 'e par DCSServerBot') }
        'en-cours' { return 'mission en cours' }
        'nom' { return ('nom refus' + $e) }
        'fichier' { return ('fichier refus' + $e) }
        'place' { return 'place insuffisante' }
        'dossier' { return 'dossier Missions non pris en charge' }
        'non-recu' { return ('fichier non re' + [string][char]0xE7 + 'u') }
        'non-ecrit' { return ('fichier non ' + $e + 'crit') }
        'tenu' { return 'fichier tenu par DCS' }
    }
    return $Cle
}

# ------------------------------------------------------------------ depot.txt
function Read-DepListe {
    param([string]$Dossier)
    $res = New-Object System.Collections.ArrayList
    $t = Read-PilTexte -Chemin ([System.IO.Path]::Combine($Dossier, 'depot.txt'))
    if ($null -ne $t) {
        foreach ($l in $t.Split([char]10)) {
            $c = ConvertFrom-PilLigne -Texte $l -Tag 'RRDEPOT' -N 17
            if (($null -eq $c) -or ($c[2] -notmatch '\A[A-Za-z0-9-]{1,64}\z')) { continue }
            $essais = 0
            $octets = [long]0
            $null = [int]::TryParse($c[5], [ref]$essais)
            $null = [long]::TryParse($c[9], [ref]$octets)
            $null = $res.Add([pscustomobject]@{ Id = $c[2]; Type = $c[3]; Etat = $c[4]; Essais = $essais; Debut = $c[6]; Instant = $c[7]; Nom = $c[8]; Octets = $octets
                    Sha = $c[10]; Remplacer = $c[11]; Chemin = $c[12]; Extra = $c[13]; Statut = $c[14]; Detail = $c[15] })
        }
    }
    return , $res
}

function Save-DepListe {
    param([string]$Dossier, $Liste)
    $f = [System.IO.Path]::Combine($Dossier, 'depot.txt')
    if ($Liste.Count -eq 0) {
        if ([System.IO.File]::Exists($f)) { [System.IO.File]::Delete($f) }
        return
    }
    $t = ''
    foreach ($x in $Liste) {
        $t += (@('RRDEPOT', '1', $x.Id, $x.Type, $x.Etat, [string]$x.Essais, $x.Debut, $x.Instant, $x.Nom, [string]$x.Octets, $x.Sha, $x.Remplacer, $x.Chemin, $x.Extra,
                $x.Statut, $x.Detail, 'fin') -join "`t") + "`n"
    }
    Write-PilSur -Dossier $Dossier -Nom 'depot.txt' -Texte $t
}

function New-DepLigne {
    param([string]$Id, [string]$Type, [string]$Etat, [string]$Maintenant)
    return [pscustomobject]@{ Id = $Id; Type = $Type; Etat = $Etat; Essais = 0; Debut = $Maintenant; Instant = $Maintenant; Nom = ''; Octets = [long]0; Sha = ''
        Remplacer = ''; Chemin = ''; Extra = ''; Statut = ''; Detail = '' }
}

function Find-DepLigne {
    param($Liste, [string]$Id)
    foreach ($x in $Liste) { if ($x.Id -ceq $Id) { return $x } }
    return $null
}

function Test-DepType {
    param([string]$Type)
    return ($script:DepTypes -ccontains $Type)
}

# ------------------------------------------------------------------ les chemins
function Get-DepNorme {
    param([string]$Chemin)
    # un chemin comparable : separateurs et casse de cote ; $null si ce n'en est pas un
    if ($Chemin.Length -eq 0) { return $null }
    try { return [System.IO.Path]::GetFullPath($Chemin.Replace('\', '/')).Replace('\', '/').ToLowerInvariant() }
    catch { return $null }
}

function Get-DepMissions {
    param([string]$Instance)
    return [System.IO.Path]::Combine($Instance, 'Missions')
}

function Test-DepMissions {
    param([string]$Instance)
    # le dossier Missions de l'instance est la, ni lien ni jonction
    $p = Get-DepMissions -Instance $Instance
    return ((-not (Test-EtatLien -Chemin $p)) -and [System.IO.Directory]::Exists($p))
}

function Get-DepProvisoire {
    param([string]$Instance, [string]$Id)
    return [System.IO.Path]::Combine((Get-DepMissions -Instance $Instance), 'ReadyRoom-' + $Id + '.rrdepot')
}

function Remove-DepProvisoire {
    param([string]$Instance, [string]$Id)
    try {
        if (Test-DepMissions -Instance $Instance) { [System.IO.File]::Delete((Get-DepProvisoire -Instance $Instance -Id $Id)) }
    }
    catch { }
}

# ------------------------------------------------------------------ les listes de DCS
function Read-DepChemins {
    param([string]$Instance)
    # chemins.txt du hook : { Lu ; CoursId ; Cours (chemin de la mission en cours) ; Missions : { Id ; Chemin ; Norme } }
    $res = [pscustomobject]@{ Lu = $false; CoursId = ''; Cours = ''; Missions = (New-Object System.Collections.ArrayList) }
    try {
        if (-not (Test-PilChemin -Instance $Instance)) { return $res }
        $o = Read-EtatDebut -Chemin ([System.IO.Path]::Combine((Get-PilDossier -Instance $Instance), 'chemins.txt')) -Max 4194304
        if ($null -eq $o) { return $res }
        $lignes = $script:PilUtf8.GetString([byte[]]$o).Split([char]10)
        $tete = ConvertFrom-PilLigne -Texte $lignes[0] -Tag 'RRCHEMINS' -N 5
        if ($null -eq $tete) { return $res }
        $res.Lu = $true
        $res.CoursId = $tete[2]
        $res.Cours = $tete[3]
        for ($i = 1; $i -lt $lignes.Length; $i++) {
            $c = $lignes[$i].TrimEnd("`r").Split([char]9)
            if (($c.Length -ne 3) -or ($c[2] -cne 'fin')) { continue }
            $null = $res.Missions.Add([pscustomobject]@{ Id = $c[0]; Chemin = $c[1]; Norme = (Get-DepNorme -Chemin $c[1]) })
        }
    }
    catch { }
    return $res
}

function Test-DepDansListe {
    param($Listes, [string]$Norme)
    foreach ($m in $Listes.Missions) { if ($m.Norme -ceq $Norme) { return $true } }
    return $false
}

function Test-DepDansDcs {
    param([string]$Instance, [string]$Chemin)
    # la liste de CETTE instance, relue a l'instant : DCS tourne et la mission y est, son fichier ne bouge pas
    $n = Get-DepNorme -Chemin $Chemin
    if ($null -eq $n) { return $true }
    if (-not (Test-DepDansListe -Listes (Read-DepChemins -Instance $Instance) -Norme $n)) { return $false }
    return (-not (Test-PilArret -Instance $Instance))
}

function Test-DepEnCours {
    param([string]$Chemin)
    # la mission en cours d'une instance dont DCS tourne est ce fichier
    $n = Get-DepNorme -Chemin $Chemin
    if ($null -eq $n) { return $false }
    foreach ($i in $script:PilInstances) {
        $c = Read-DepChemins -Instance $i.Chemin
        if ($c.Cours.Length -eq 0) { continue }
        if (((Get-DepNorme -Chemin $c.Cours) -ceq $n) -and (-not (Test-PilArret -Instance $i.Chemin))) { return $true }
    }
    return $false
}

function Test-DepTenuAilleurs {
    param([string]$Instance, [string]$Chemin, [switch]$Aussi)
    # la liste d'une autre instance porte ce fichier : son chemins.txt, ou son Config\serverSettings.lua (lu seulement), pour tout dossier a cote de celui-ci
    # ($Aussi : le serverSettings.lua de cette instance compte aussi)
    $n = Get-DepNorme -Chemin $Chemin
    if ($null -eq $n) { return $true }
    $ici = Get-DepNorme -Chemin $Instance
    $dossiers = @()
    foreach ($i in $script:PilInstances) { $dossiers += $i.Chemin }
    try { $dossiers += [System.IO.Directory]::GetDirectories([System.IO.Path]::GetDirectoryName($Instance)) } catch { }
    foreach ($d in @($dossiers)) {
        $soi = ((Get-DepNorme -Chemin $d) -ceq $ici)
        if ((-not $soi) -and (Test-DepDansListe -Listes (Read-DepChemins -Instance $d) -Norme $n)) { return $true }
        if ($soi -and (-not $Aussi)) { continue }
        try {
            $f = [System.IO.Path]::Combine($d, 'Config', 'serverSettings.lua')
            $o = Read-EtatDebut -Chemin $f -Max 1048576
            if ($null -eq $o) { continue }
            foreach ($m in [regex]::Matches($script:PilUtf8.GetString([byte[]]$o), '"((?:[^"\\\r\n]|\\.)*)"')) {
                $v = [regex]::Replace($m.Groups[1].Value, '\\(.)', '$1')
                if ($v.EndsWith('.miz', [System.StringComparison]::OrdinalIgnoreCase) -and ((Get-DepNorme -Chemin $v) -ceq $n)) { return $true }
            }
        }
        catch { }
    }
    return $false
}

function Test-DepPret {
    param([string]$Instance)
    # le hook en service sait ajouter et retirer : un signe de vie recent d'un noyau 1.13.0 au moins, et sa liste
    try {
        if (-not (Test-PilPilotable -Instance $Instance)) { return $false }
        $c = Read-PilLigne -Dossier (Get-PilDossier -Instance $Instance) -Nom 'vie.txt' -Tag 'RRVIE' -N 5
        if (($null -eq $c) -or ((New-Object System.Version($c[3])) -lt $script:DepNoyau)) { return $false }
        return (Read-DepChemins -Instance $Instance).Lu
    }
    catch { return $false }
}

# ------------------------------------------------------------------ DCSServerBot
function Test-DepBot {
    param([string]$Instance)
    # pose sur l'instance : son hook y est, comme le hook Ready Room le reconnait
    try { return (Test-Path -LiteralPath ([System.IO.Path]::Combine($Instance, 'Scripts', 'Hooks', 'DCSServerBotGameGui.lua'))) }
    catch { return $false }
}

function Test-DepBotGarde {
    param([string]$Instance, [string]$Nom)
    # DCSServerBot garde une copie de cette mission (Missions\.dcssb) qu'il remettrait par-dessus la notre : on regarde qu'elle existe,
    # sans rien lire, ecrire ni effacer la-dedans
    if (-not (Test-DepBot -Instance $Instance)) { return $false }
    $d = [System.IO.Path]::Combine((Get-DepMissions -Instance $Instance), '.dcssb')
    foreach ($n in ($Nom + '.orig'), $Nom) { if (Test-Path -LiteralPath ([System.IO.Path]::Combine($d, $n))) { return $true } }
    return $false
}

# ------------------------------------------------------------------ les controles
function Test-DepNom {
    param($Nom)
    # un nom de fichier .miz, 100 caracteres au plus, que Windows accepte tel quel : jamais un chemin
    if (($Nom -isnot [string]) -or ($Nom.Length -lt 5) -or ($Nom.Length -gt 100)) { return $false }
    if (-not $Nom.EndsWith('.miz', [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
    if ([regex]::IsMatch($Nom, '[\x00-\x1F<>:"/\\|?*]')) { return $false }
    return (-not [regex]::IsMatch($Nom, '(?i)\A(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9\u00b9\u00b2\u00b3]|LPT[0-9\u00b9\u00b2\u00b3]) *(\.|\z)'))
}

function Get-DepSomme {
    param([string]$Chemin)
    $f = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
    try {
        $s = [System.Security.Cryptography.SHA256]::Create()
        try { return ([System.BitConverter]::ToString($s.ComputeHash($f))).Replace('-', '').ToLowerInvariant() }
        finally { $s.Dispose() }
    }
    finally { $f.Dispose() }
}

function Test-DepContenu {
    param([string]$Chemin, [long]$Octets, [string]$Sha)
    # le fichier a la taille et la somme annoncees ; ni lien ni dossier
    try {
        if ((Test-EtatLien -Chemin $Chemin) -or (-not [System.IO.File]::Exists($Chemin))) { return $false }
        if ((New-Object System.IO.FileInfo($Chemin)).Length -ne $Octets) { return $false }
        return ((Get-DepSomme -Chemin $Chemin) -ceq $Sha.ToLowerInvariant())
    }
    catch { return $false }
}

function Test-DepMission {
    param([string]$Chemin)
    # une archive zip lisible qui porte " mission " a sa racine ; rien n'en est extrait
    try {
        Add-Type -AssemblyName System.IO.Compression
        $f = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
        try {
            $z = New-Object System.IO.Compression.ZipArchive($f, [System.IO.Compression.ZipArchiveMode]::Read)
            try {
                foreach ($e in $z.Entries) { if ($e.FullName -ceq 'mission') { return $true } }
                return $false
            }
            finally { $z.Dispose() }
        }
        finally { $f.Dispose() }
    }
    catch { return $false }
}

function Get-DepPlace {
    param([string]$Chemin)
    # la place libre du disque, ou $null si elle ne se lit pas
    try { return (New-Object System.IO.DriveInfo([System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($Chemin)))).AvailableFreeSpace }
    catch { return $null }
}

# ------------------------------------------------------------------ la corbeille
function New-DepCorbeilleNom {
    param([string]$Instance, [string]$Chemin)
    # <Missions>\ReadyRoom-corbeille\<AAAAMMJJ-HHMMSS>_<nom>.miz.corbeille (UTC), un numero si le nom est pris ; jamais a travers un lien (erreur).
    # Pas de .miz au bout : DCSServerBot (autoscan) remettrait dans la liste ce qu'on vient de supprimer.
    $d = [System.IO.Path]::Combine((Get-DepMissions -Instance $Instance), $script:DepCorbeille)
    if (Test-EtatLien -Chemin $d) { throw (New-Object System.IO.IOException('corbeille')) }
    $null = [System.IO.Directory]::CreateDirectory($d)
    $base = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss', [System.Globalization.CultureInfo]::InvariantCulture) + '_' + [System.IO.Path]::GetFileNameWithoutExtension($Chemin.Replace('\', '/'))
    $f = [System.IO.Path]::Combine($d, $base + '.miz.corbeille')
    for ($n = 2; (Test-Path -LiteralPath $f); $n++) { $f = [System.IO.Path]::Combine($d, $base + '_' + $n + '.miz.corbeille') }
    return $f
}

function Clear-DepCorbeille {
    param([string]$Instance, [string]$Dossier)
    # une fois par jour : les fichiers qui ont la forme de la corbeille et une date de plus de 30 jours ; rien d'autre, jamais un dossier, jamais un lien
    $jour = [DateTime]::UtcNow.ToString('yyyy-MM-dd', [System.Globalization.CultureInfo]::InvariantCulture)
    $marque = [System.IO.Path]::Combine($Dossier, 'menage.txt')
    if ((Read-PilTexte -Chemin $marque) -ceq $jour) { return }
    if (-not (Test-DepMissions -Instance $Instance)) { return }
    $d = [System.IO.Path]::Combine((Get-DepMissions -Instance $Instance), $script:DepCorbeille)
    if ((Test-EtatLien -Chemin $d) -or (-not [System.IO.Directory]::Exists($d))) { return }
    $limite = [DateTime]::UtcNow.AddDays(- $script:DepCorbeilleJours)
    foreach ($f in [System.IO.Directory]::GetFiles($d)) {
        $m = [regex]::Match([System.IO.Path]::GetFileName($f), '\A([0-9]{8}-[0-9]{6})_.+\.miz\.corbeille\z')
        if (-not $m.Success) { continue }
        $date = [DateTime]::MinValue
        $style = [System.Globalization.DateTimeStyles]([System.Globalization.DateTimeStyles]::AssumeUniversal -bor [System.Globalization.DateTimeStyles]::AdjustToUniversal)
        if (-not [DateTime]::TryParseExact($m.Groups[1].Value, 'yyyyMMdd-HHmmss', [System.Globalization.CultureInfo]::InvariantCulture, $style, [ref]$date)) { continue }
        if (($date -ge $limite) -or (Test-EtatLien -Chemin $f)) { continue }
        try { [System.IO.File]::Delete($f) } catch { }
    }
    Write-PilFichier -Dossier $Dossier -Nom 'menage.txt' -Texte $jour
}

function Move-DepFichier {
    param([string]$Source, [string]$Cible)
    # un renommage, jamais sur un fichier qui existe
    [System.IO.File]::Move($Source, $Cible)
}

function Switch-DepFichier {
    param([string]$Neuf, [string]$Cible, [string]$Ancien)
    # le remplacement en un geste : l'ancien part a la corbeille. S'il echoue a mi-chemin (Windows), l'ancien revient a sa place
    try { [System.IO.File]::Replace($Neuf, $Cible, $Ancien) }
    catch {
        if ((-not [System.IO.File]::Exists($Cible)) -and [System.IO.File]::Exists($Ancien)) { [System.IO.File]::Move($Ancien, $Cible) }
        throw
    }
}

# ------------------------------------------------------------------ le telechargement : un fil a part
$script:DepScript = {
    param($Etat, [string]$Adresse, [string]$Jeton, [string]$Version, [string]$Chemin, [long]$Octets, [double]$SansOctetS)
    $code = 'reseau'
    $client = $null
    $req = $null
    $rep = $null
    $flux = $null
    $f = $null
    try {
        Add-Type -AssemblyName System.Net.Http
        $h = New-Object System.Net.Http.HttpClientHandler
        $h.AllowAutoRedirect = $false
        $client = New-Object System.Net.Http.HttpClient($h)
        $client.Timeout = [System.Threading.Timeout]::InfiniteTimeSpan
        $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Get, $Adresse)
        $null = $req.Headers.TryAddWithoutValidation('Authorization', 'Bearer ' + $Jeton)
        $null = $req.Headers.TryAddWithoutValidation('X-RR-Agent-Version', $Version)
        $muet = [System.Diagnostics.Stopwatch]::StartNew()
        $t = $client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead)
        while (-not $t.Wait(100)) { if ($Etat.Arret -or ($muet.Elapsed.TotalSeconds -ge $SansOctetS)) { return } }
        $rep = $t.Result
        $n = [int]$rep.StatusCode
        if ($n -ne 200) {
            if (($n -ge 300) -and ($n -lt 500) -and ($n -ne 408) -and ($n -ne 429)) { $code = 'refus' }
            return
        }
        $long = $rep.Content.Headers.ContentLength
        if (($null -eq $long) -or ([long]$long -ne $Octets)) { $code = 'longueur'; return }
        $flux = $rep.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        try { $f = New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None) }
        catch { $code = 'ecriture'; return }
        $buf = New-Object byte[] 65536
        $lu = [long]0
        while ($true) {
            $muet.Restart()
            $t = $flux.ReadAsync($buf, 0, $buf.Length)
            while (-not $t.Wait(100)) { if ($Etat.Arret -or ($muet.Elapsed.TotalSeconds -ge $SansOctetS)) { return } }
            $k = [int]$t.Result
            if ($k -le 0) { break }
            if ($Etat.Arret) { return }
            $lu += $k
            if ($lu -gt $Octets) { $code = 'longueur'; return }
            try { $f.Write($buf, 0, $k) } catch { $code = 'ecriture'; return }
        }
        if ($lu -eq $Octets) {
            try { $f.Flush(); $code = 'ok' } catch { $code = 'ecriture' }
        }
    }
    catch { }
    finally {
        if ($null -ne $f) { try { $f.Dispose() } catch { $code = 'ecriture' } }
        foreach ($o in $flux, $rep, $req, $client) { if ($null -ne $o) { try { $o.Dispose() } catch { } } }
        $Etat.Code = $code
        $Etat.Fin = $true
    }
}.ToString()

function Start-DepTransfert {
    param($Instance, [string]$Dossier, $Ligne)
    $base = Get-OrdresAdresse -AdresseRrlog $script:PilCfg.Adresse
    if ($null -eq $base) { return }
    $adresse = $base.Substring(0, $base.Length - 'ordres'.Length) + 'missions/fichiers/' + $Ligne.Id
    $prov = Get-DepProvisoire -Instance $Instance.Chemin -Id $Ligne.Id
    [System.IO.File]::Delete($prov)
    # Windows PowerShell 5.1 : deux connexions par hote a defaut ; le GET en attente et le fichier les prendraient, les POST attendraient
    try {
        $point = [System.Net.ServicePointManager]::FindServicePoint([Uri]$adresse)
        if ($point.ConnectionLimit -lt 8) { $point.ConnectionLimit = 8 }
    }
    catch { }
    $etat = [hashtable]::Synchronized(@{ Arret = $false; Fin = $false; Code = '' })
    $ps = [System.Management.Automation.PowerShell]::Create()
    $null = $ps.AddScript($script:DepScript)
    foreach ($a in $etat, $adresse, $script:PilCfg.Jeton, (Get-OrdresVersion -Paquet $script:PilPaquet), $prov, $Ligne.Octets, [double]$script:DepSansOctetS) { $null = $ps.AddArgument($a) }
    $script:DepCours = [pscustomobject]@{ Id = $Ligne.Id; Dossier = $Dossier; Prov = $prov; Etat = $etat; Ps = $ps; Async = $ps.BeginInvoke() }
}

function Close-DepFil {
    # le fil est arrete et rendu ; le fichier provisoire reste
    $c = $script:DepCours
    if ($null -eq $c) { return }
    $script:DepCours = $null
    $c.Etat.Arret = $true
    try {
        if (-not $c.Async.AsyncWaitHandle.WaitOne(5000)) { $c.Ps.Stop() }
        $c.Ps.Dispose()
    }
    catch { }
}

function Stop-DepTransfert {
    # coupe (fin du passage, signal de cession, case decochee, 15 min) : le provisoire est efface, le fichier repartira de zero
    $c = $script:DepCours
    if ($null -eq $c) { return }
    Close-DepFil
    $script:DepTentes[$c.Id] = $true
    try { [System.IO.File]::Delete($c.Prov) } catch { }
}

# ------------------------------------------------------------------ les ordres
function Invoke-DepOrdre {
    param($X, $Instance, [string]$Dossier, $Suivi, $Entree)
    # un ordre mission-deposer ou mission-supprimer : $null (pris : suivi, depot.txt et ordre.txt ecrits), ou @(statut, detail) a rendre tout de suite
    $id = $Entree.Id
    $maintenant = $Entree.Depose
    if (Test-PilArret -Instance $Instance.Chemin) { return @('refuse', (Get-PilTexte 'arrete')) }
    if (-not (Test-DepPret -Instance $Instance.Chemin)) { return @('refuse', (Get-PilTexte 'pret')) }          # avant tout telechargement
    $listes = Read-DepChemins -Instance $Instance.Chemin
    $depot = Read-DepListe -Dossier $Dossier

    if ($Entree.Type -ceq 'mission-supprimer') {
        $occupe = ([System.IO.File]::Exists([System.IO.Path]::Combine($Dossier, 'ordre.txt')) -or [System.IO.File]::Exists([System.IO.Path]::Combine($Dossier, 'pris.txt')))
        foreach ($y in $Suivi) { if (($y.Id -cne $id) -and ($y.Statut.Length -eq 0) -and (@('mission-annuler', 'pause-auto', 'mission-deposer') -cnotcontains $y.Type)) { $occupe = $true } }
        if ($occupe) { return @('refuse', (Get-PilTexte 'tard')) }
        $m = Get-PilValeur $X 'mission'
        $vise = $null
        if (($m -is [string]) -and ($m -match '\A[A-Za-z0-9-]{1,64}\z')) { foreach ($y in $listes.Missions) { if ($y.Id -ceq $m) { $vise = $y; break } } }
        if ($null -eq $vise) { return @('refuse', (Get-PilTexte 'introuvable')) }
        if ($listes.CoursId -ceq $vise.Id) { return @('refuse', (Get-DepTexte 'en-cours')) }
        $l = New-DepLigne -Id $id -Type $Entree.Type -Etat 'retrait' -Maintenant $maintenant
        $l.Chemin = $vise.Chemin
        $null = $depot.Add($l)
        Save-PilSuivi -Dossier $Dossier -Suivi $Suivi
        Save-DepListe -Dossier $Dossier -Liste $depot
        Write-DepOrdreHook -Dossier $Dossier -Id $id -Type 'mission-retirer' -Mission $vise.Id -Instant $maintenant
        Write-PilLog ('ordre ' + $id + ' ' + $Entree.Type + ' : depose')
        return $null
    }

    $nom = Get-PilValeur $X 'nom'
    if (-not (Test-DepNom $nom)) { return @('refuse', (Get-DepTexte 'nom')) }
    $octets = Get-PilValeur $X 'octets'
    $sha = Get-PilValeur $X 'sha256'
    if (-not (($octets -is [int]) -or ($octets -is [long]) -or ($octets -is [double]) -or ($octets -is [decimal]))) { return @('refuse', (Get-DepTexte 'fichier')) }
    if (($octets -lt 1) -or ($octets -gt $script:DepTailleMax) -or ([Math]::Floor($octets) -ne $octets) -or ($sha -isnot [string]) -or ($sha -notmatch '\A[0-9A-Fa-f]{64}\z')) {
        return @('refuse', (Get-DepTexte 'fichier'))
    }
    $octets = [long]$octets
    $sha = $sha.ToLowerInvariant()
    if (-not (Test-DepMissions -Instance $Instance.Chemin)) { return @('refuse', (Get-DepTexte 'dossier')) }
    $cible = [System.IO.Path]::Combine((Get-DepMissions -Instance $Instance.Chemin), $nom)
    if (Test-DepBotGarde -Instance $Instance.Chemin -Nom $nom) { return @('refuse', (Get-DepTexte 'bot')) }          # avant tout telechargement
    $remplacer = Get-PilValeur $X 'remplacer'
    if ((Test-DepEnCours -Chemin $cible) -or (($remplacer -is [string]) -and ($remplacer.Length -gt 0) -and ($listes.CoursId -ceq $remplacer))) { return @('refuse', (Get-DepTexte 'en-cours')) }
    $la = ((Test-Path -LiteralPath $cible) -or (Test-EtatLien -Chemin $cible))
    $fichier = ([System.IO.File]::Exists($cible) -and (-not (Test-EtatLien -Chemin $cible)))
    $etat = 'attente'
    if ($null -ne $remplacer) {
        # remplacer designe, par la liste, le fichier qui porte ce nom
        $vise = $null
        foreach ($y in $listes.Missions) { if (($remplacer -is [string]) -and ($y.Id -ceq $remplacer)) { $vise = $y; break } }
        if (($null -eq $vise) -or ($vise.Norme -cne (Get-DepNorme -Chemin $cible)) -or ($la -and (-not $fichier))) { return @('refuse', (Get-DepTexte 'existe')) }
    }
    elseif ($la) {
        # deja la, hors de la liste, et le meme contenu : ajoute sans rien ecrire
        if ((-not $fichier) -or (Test-DepDansListe -Listes $listes -Norme (Get-DepNorme -Chemin $cible)) -or (-not (Test-DepContenu -Chemin $cible -Octets $octets -Sha $sha))) {
            return @('refuse', (Get-DepTexte 'existe'))
        }
        $etat = 'meme'
    }
    if ($etat -ceq 'attente') {
        $place = Get-DepPlace -Chemin (Get-DepMissions -Instance $Instance.Chemin)
        if (($null -ne $place) -and ($place -lt ($script:DepPlaceFacteur * $octets))) { return @('refuse', (Get-DepTexte 'place')) }
    }
    $l = New-DepLigne -Id $id -Type $Entree.Type -Etat $etat -Maintenant $maintenant
    $l.Nom = $nom
    $l.Octets = $octets
    $l.Sha = $sha
    if ($null -ne $remplacer) { $l.Remplacer = [string]$remplacer }
    $l.Chemin = $cible
    if ($etat -ceq 'meme') { $l.Extra = 'meme' }
    $null = $depot.Add($l)
    Save-PilSuivi -Dossier $Dossier -Suivi $Suivi
    Save-DepListe -Dossier $Dossier -Liste $depot
    Write-PilLog ('ordre ' + $id + ' ' + $Entree.Type + ' : depose')
    return $null
}

function Write-DepOrdreHook {
    param([string]$Dossier, [string]$Id, [string]$Type, [string]$Mission, [string]$Instant)
    Write-PilFichier -Dossier $Dossier -Nom 'ordre.txt' -Texte ((@('RRORDRE', '1', $Id, $Type, $Instant, $Mission, '', '', '0', '', '', 'fin') -join "`t") + "`n")
}

# ------------------------------------------------------------------ le suivi d'un depot ou d'une suppression
function Set-DepFin {
    param($Ctx, $Ligne, $Entree, [string]$Statut, [string]$Detail)
    # le resultat au suivi d'abord, puis la ligne et le provisoire s'en vont
    if ($null -ne $Entree) {
        Set-PilResultat -Entree $Entree -Statut $Statut -Detail $Detail
        Save-PilSuivi -Dossier $Ctx.Dossier -Suivi $Ctx.Suivi
    }
    $Ctx.Depot.Remove($Ligne)
    Save-DepListe -Dossier $Ctx.Dossier -Liste $Ctx.Depot
    if ($Ligne.Type -ceq 'mission-deposer') { Remove-DepProvisoire -Instance $Ctx.Instance.Chemin -Id $Ligne.Id }
}

function Test-DepLibre {
    param([string]$Dossier, $Suivi, [string]$Id)
    # aucun ordre pour le hook : le fichier peut se poser. Un autre depot qui telecharge n'occupe pas l'instance.
    foreach ($nom in 'ordre.txt', 'prise.txt', 'pris.txt', 'pris.tenu', 'annule.txt') { if ([System.IO.File]::Exists([System.IO.Path]::Combine($Dossier, $nom))) { return $false } }
    foreach ($y in $Suivi) { if (($y.Id -cne $Id) -and ($y.Statut.Length -eq 0) -and (@('mission-annuler', 'pause-auto', 'mission-deposer') -cnotcontains $y.Type)) { return $false } }
    return $true
}

function Complete-DepTransfert {
    param($Ctx, $Ligne, $Entree)
    $code = [string]$script:DepCours.Etat.Code
    $prov = $script:DepCours.Prov
    Close-DepFil
    $script:DepTentes[$Ligne.Id] = $true
    if ($code -ceq 'ok') {
        if ((Test-DepContenu -Chemin $prov -Octets $Ligne.Octets -Sha $Ligne.Sha) -and (Test-DepMission -Chemin $prov)) {
            $Ligne.Etat = 'recu'
            $Ligne.Instant = Format-EtatDate -Date ([DateTime]::UtcNow)
            Save-DepListe -Dossier $Ctx.Dossier -Liste $Ctx.Depot
        }
        else { Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'fichier') }
        return
    }
    Remove-DepProvisoire -Instance $Ctx.Instance.Chemin -Id $Ligne.Id
    if ($code -ceq 'longueur') { Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'fichier') }
    elseif ($code -ceq 'ecriture') { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'non-ecrit') }
    elseif (($code -ceq 'refus') -or ($Ligne.Essais -ge $script:DepEssais) -or ((Get-PilAge -Instant $Ligne.Debut -Maintenant ([DateTime]::UtcNow)) -ge $script:DepTotalS)) {
        Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'non-recu')
    }
}

function Update-DepAttente {
    param($Ctx, $Ligne, $Entree)
    $age = Get-PilAge -Instant $Ligne.Debut -Maintenant ([DateTime]::UtcNow)
    if (($null -ne $script:DepCours) -and ($script:DepCours.Id -ceq $Ligne.Id)) {
        if ($script:DepCours.Etat.Fin) {
            Complete-DepTransfert $Ctx $Ligne $Entree
            if ($Ligne.Etat -ceq 'recu' -and ($Entree.Statut.Length -eq 0)) { Update-DepPose $Ctx $Ligne $Entree }
            return
        }
        if ($age -ge $script:DepTotalS) {
            Stop-DepTransfert
            Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'non-recu')
            return
        }
    }
    elseif ($script:PilFermee) { return }
    elseif (($age -ge $script:DepTotalS) -or (($Ligne.Essais -ge $script:DepEssais) -and (-not $script:DepTentes.ContainsKey($Ligne.Id)))) {
        Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'non-recu')
        return
    }
    elseif ($script:DepTentes.ContainsKey($Ligne.Id)) {
        if ($Ligne.Essais -ge $script:DepEssais) { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'non-recu') }
        return
    }
    else {
        if ((-not $Ctx.Canal) -or ($null -ne $script:DepCours) -or (Test-OrdresCeder) -or (($script:OrdresFinS - $script:Debut.Elapsed.TotalSeconds) -lt $script:DepResteMinS)) { return }
        if (-not (Test-DepMissions -Instance $Ctx.Instance.Chemin)) { Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'dossier'); return }
        $Ligne.Essais = $Ligne.Essais + 1          # compte avant de commencer : un passage tue compte son essai
        Save-DepListe -Dossier $Ctx.Dossier -Liste $Ctx.Depot
        try { Start-DepTransfert -Instance $Ctx.Instance -Dossier $Ctx.Dossier -Ligne $Ligne }
        catch {
            Write-PilErreur $_.Exception
            $script:DepTentes[$Ligne.Id] = $true
            return
        }
    }
    if (($Entree.Dit -cne 'telechargement') -and ((Send-PilStatut -Id $Ligne.Id -Statut 'en-cours' -Detail (Get-DepTexte 'telechargement')) -ge 0)) {
        $Entree.Dit = 'telechargement'
        Save-PilSuivi -Dossier $Ctx.Dossier -Suivi $Ctx.Suivi
    }
}

function Complete-DepAjout {
    param($Ctx, $Ligne, $Entree)
    # le fichier est la, le hook a l'ordre : le hook l'ajoute, ou le fichier neuf s'en va
    $Ligne.Etat = 'ajout'
    $Ligne.Instant = Format-EtatDate -Date ([DateTime]::UtcNow)
    Save-DepListe -Dossier $Ctx.Dossier -Liste $Ctx.Depot
    Write-DepOrdreHook -Dossier $Ctx.Dossier -Id $Ligne.Id -Type 'mission-ajouter' -Mission $Ligne.Nom -Instant $Ligne.Instant
}

function Update-DepPose {
    param($Ctx, $Ligne, $Entree)
    # un fichier recu et verifie (ou le meme, deja la) se pose quand l'instance est libre
    if ($script:PilFermee) { return }
    $inst = $Ctx.Instance.Chemin
    $cible = $Ligne.Chemin
    $prov = Get-DepProvisoire -Instance $inst -Id $Ligne.Id
    $meme = ($Ligne.Extra -ceq 'meme')
    # un passage coupe juste apres la pose : le fichier est a sa place, le provisoire n'est plus la
    $pose = ((-not $meme) -and (-not [System.IO.File]::Exists($prov)) -and (Test-DepContenu -Chemin $cible -Octets $Ligne.Octets -Sha $Ligne.Sha))
    if ($pose -and ($Ligne.Remplacer.Length -gt 0)) { Set-DepFin $Ctx $Ligne $Entree 'fait' (Get-DepTexte 'remplacee'); return }
    if ((Get-PilAge -Instant $Ligne.Debut -Maintenant ([DateTime]::UtcNow)) -ge $script:DepTotalS) {
        if ($pose) { Remove-DepNeuf $Ctx $Ligne }          # jamais un fichier neuf laisse hors de la liste
        if ($meme) { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-PilTexte 'muet') }
        else { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'non-ecrit') }
        return
    }
    if (-not (Test-DepLibre -Dossier $Ctx.Dossier -Suivi $Ctx.Suivi -Id $Ligne.Id)) { return }
    if ((Test-PilArret -Instance $inst) -or (-not (Test-DepPret -Instance $inst))) { return }
    if ($pose) { Complete-DepAjout $Ctx $Ligne $Entree; return }
    if (-not (Test-DepMissions -Instance $inst)) { Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'dossier'); return }
    if (Test-DepEnCours -Chemin $cible) { Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'en-cours'); return }
    if (Test-DepBotGarde -Instance $inst -Nom $Ligne.Nom) { Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'bot'); return }          # apparue depuis
    if ($meme) {
        if (Test-DepContenu -Chemin $cible -Octets $Ligne.Octets -Sha $Ligne.Sha) { Complete-DepAjout $Ctx $Ligne $Entree }
        else { Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'existe') }
        return
    }
    if (-not (Test-DepContenu -Chemin $prov -Octets $Ligne.Octets -Sha $Ligne.Sha)) { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'non-ecrit'); return }
    $la = ((Test-Path -LiteralPath $cible) -or (Test-EtatLien -Chemin $cible))
    if ($Ligne.Remplacer.Length -gt 0) {
        $listes = Read-DepChemins -Instance $inst
        $vise = $null
        foreach ($y in $listes.Missions) { if ($y.Id -ceq $Ligne.Remplacer) { $vise = $y; break } }
        if (($null -eq $vise) -or ($vise.Norme -cne (Get-DepNorme -Chemin $cible)) -or ($la -and ((Test-EtatLien -Chemin $cible) -or (-not [System.IO.File]::Exists($cible))))) {
            Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'existe')
            return
        }
        try {
            if ($la) {
                $ancien = New-DepCorbeilleNom -Instance $inst -Chemin $cible
                $Ligne.Etat = 'remplacer'
                $Ligne.Extra = $ancien
                Save-DepListe -Dossier $Ctx.Dossier -Liste $Ctx.Depot
                Switch-DepFichier -Neuf $prov -Cible $cible -Ancien $ancien
            }
            else { Move-DepFichier -Source $prov -Cible $cible }
            Set-DepFin $Ctx $Ligne $Entree 'fait' (Get-DepTexte 'remplacee')
        }
        catch {
            $e = Get-ErreurInterne -Ex $_.Exception
            if ($e -is [System.IO.IOException]) { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'tenu') }
            else { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'non-ecrit') }
        }
        return
    }
    if ($la) { Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'existe'); return }
    try { Move-DepFichier -Source $prov -Cible $cible }
    catch {
        if (Test-Path -LiteralPath $cible) { Set-DepFin $Ctx $Ligne $Entree 'refuse' (Get-DepTexte 'existe') }
        else { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-DepTexte 'non-ecrit') }
        return
    }
    Complete-DepAjout $Ctx $Ligne $Entree
}

function Remove-DepNeuf {
    param($Ctx, $Ligne)
    # le fichier que cet ordre a ecrit et qu'aucune liste ne porte s'en va ; jamais un fichier qui etait deja la
    if (($Ligne.Extra -ceq 'meme') -or ($Ligne.Remplacer.Length -gt 0)) { return }
    if (Test-DepDansDcs -Instance $Ctx.Instance.Chemin -Chemin $Ligne.Chemin) { return }
    if (Test-DepTenuAilleurs -Instance $Ctx.Instance.Chemin -Chemin $Ligne.Chemin -Aussi) { return }
    if (Test-DepContenu -Chemin $Ligne.Chemin -Octets $Ligne.Octets -Sha $Ligne.Sha) {
        try { [System.IO.File]::Delete($Ligne.Chemin) } catch { Write-PilErreur $_.Exception }
    }
}

function Test-DepSansReponse {
    param($Ctx, $Ligne)
    # le hook ne repondra plus : l'ordre est retire, ou plus aucun fichier ne le porte
    $arrete = Test-PilArret -Instance $Ctx.Instance.Chemin
    $age = Get-PilAge -Instant $Ligne.Instant -Maintenant ([DateTime]::UtcNow)
    if (($null -ne $Ctx.Pris) -and ($Ctx.Pris[2] -ceq $Ligne.Id)) {
        return (($arrete -or ($age -ge $script:PilChargementS)) -and (Remove-PilOrdre -Dossier $Ctx.Dossier -Nom 'pris.txt' -Id $Ligne.Id))
    }
    if (($null -ne $Ctx.Ordre) -and ($Ctx.Ordre[2] -ceq $Ligne.Id)) {
        return (($arrete -or ($age -ge $script:PilPriseS)) -and (Remove-PilOrdre -Dossier $Ctx.Dossier -Nom 'ordre.txt' -Id $Ligne.Id))
    }
    if ($Ctx.EnPrise) { return ($age -ge $script:PilChargementS) }
    return ($age -gt $script:PilPriseS)
}

function Update-DepListeAjout {
    param($Ctx, $Ligne, $Entree)
    if ($Ligne.Statut -ceq 'fait') { Set-DepFin $Ctx $Ligne $Entree 'fait' (Get-DepTexte 'ajoutee'); return }
    if (($Ligne.Statut.Length -eq 0) -and (-not (Test-DepSansReponse $Ctx $Ligne))) { return }
    $listes = Read-DepChemins -Instance $Ctx.Instance.Chemin
    if (Test-DepDansListe -Listes $listes -Norme (Get-DepNorme -Chemin $Ligne.Chemin)) { Set-DepFin $Ctx $Ligne $Entree 'fait' (Get-DepTexte 'ajoutee'); return }
    Remove-DepNeuf $Ctx $Ligne
    if ($Ligne.Statut.Length -gt 0) { Set-DepFin $Ctx $Ligne $Entree $Ligne.Statut $Ligne.Detail }
    else { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-PilTexte 'muet') }
}

function Update-DepRetrait {
    param($Ctx, $Ligne, $Entree)
    if ($Ligne.Statut -ceq 'fait') {
        $Ligne.Etat = 'ranger'
        Save-DepListe -Dossier $Ctx.Dossier -Liste $Ctx.Depot
        Update-DepRanger $Ctx $Ligne $Entree
        return
    }
    if ($Ligne.Statut.Length -gt 0) { Set-DepFin $Ctx $Ligne $Entree $Ligne.Statut $Ligne.Detail; return }
    if (-not (Test-DepSansReponse $Ctx $Ligne)) { return }
    # sans reponse : le fichier ne bouge jamais
    $listes = Read-DepChemins -Instance $Ctx.Instance.Chemin
    if ($listes.Lu -and (-not (Test-DepDansListe -Listes $listes -Norme (Get-DepNorme -Chemin $Ligne.Chemin)))) { Set-DepFin $Ctx $Ligne $Entree 'fait' (Get-DepTexte 'gardee') }
    else { Set-DepFin $Ctx $Ligne $Entree 'echec' (Get-PilTexte 'muet') }
}

function Test-DepRangeable {
    param([string]$Instance, [string]$Chemin)
    # le fichier est un .miz du dossier Missions de l'instance (sans lien sur la route), hors de la corbeille, qu'aucune autre liste ne porte
    if (-not (Test-DepMissions -Instance $Instance)) { return $false }
    $racine = Get-DepNorme -Chemin (Get-DepMissions -Instance $Instance)
    $n = Get-DepNorme -Chemin $Chemin
    if (($null -eq $n) -or ($null -eq $racine) -or (-not $n.StartsWith($racine + '/', [System.StringComparison]::Ordinal)) -or (-not $n.EndsWith('.miz'))) { return $false }
    if ($n.StartsWith($racine + '/' + $script:DepCorbeille.ToLowerInvariant() + '/', [System.StringComparison]::Ordinal)) { return $false }
    $p = [System.IO.Path]::GetFullPath($Chemin.Replace('\', '/'))
    while (($null -ne $p) -and ((Get-DepNorme -Chemin $p) -cne $racine)) {
        if (Test-EtatLien -Chemin $p) { return $false }
        $p = [System.IO.Path]::GetDirectoryName($p)
    }
    if ((Test-DepDansDcs -Instance $Instance -Chemin $Chemin) -or (Test-DepEnCours -Chemin $Chemin)) { return $false }
    return (-not (Test-DepTenuAilleurs -Instance $Instance -Chemin $Chemin))
}

function Add-DepParti {
    param([string]$Dossier, [string]$Chemin)
    # le hook apprend que le fichier d'une mission retiree est a la corbeille ; tant qu'il ne le sait pas, le retrait le dit reste en place
    try {
        $t = Read-PilTexte -Chemin ([System.IO.Path]::Combine($Dossier, 'parti.txt'))
        if ($null -eq $t) { $t = '' }
        Write-PilSur -Dossier $Dossier -Nom 'parti.txt' -Texte ($t + (@('RRPARTI', '1', $Chemin, 'fin') -join "`t") + "`n")
    }
    catch { Write-PilErreur $_.Exception }
}

function Update-DepRanger {
    param($Ctx, $Ligne, $Entree)
    # la mission est retiree de la liste : son fichier va a la corbeille, ou reste
    if ($script:PilFermee) { Set-DepFin $Ctx $Ligne $Entree 'fait' (Get-DepTexte 'gardee'); return }
    $detail = Get-DepTexte 'gardee'
    try {
        $f = $Ligne.Chemin.Replace('\', '/')
        if ((-not (Test-Path -LiteralPath $f)) -and (-not (Test-EtatLien -Chemin $f))) { $detail = Get-DepTexte 'supprimee' }
        elseif (Test-DepRangeable -Instance $Ctx.Instance.Chemin -Chemin $Ligne.Chemin) {
            Move-DepFichier -Source $f -Cible (New-DepCorbeilleNom -Instance $Ctx.Instance.Chemin -Chemin $f)
            $detail = Get-DepTexte 'supprimee'
        }
    }
    catch { Write-PilErreur $_.Exception }          # tenu par Windows : il reste
    if ($detail -ceq (Get-DepTexte 'supprimee')) { Add-DepParti -Dossier $Ctx.Dossier -Chemin $Ligne.Chemin }
    Set-DepFin $Ctx $Ligne $Entree 'fait' $detail
}

function New-DepContexte {
    param($Instance, [string]$Dossier, $Suivi, [bool]$Canal, $Ordre, $Pris, [bool]$EnPrise)
    return [pscustomobject]@{ Instance = $Instance; Dossier = $Dossier; Suivi = $Suivi; Depot = (Read-DepListe -Dossier $Dossier); Canal = $Canal
        Ordre = $Ordre; Pris = $Pris; EnPrise = $EnPrise }
}

function Update-DepInstance {
    param($Instance, [string]$Dossier, $Suivi, [bool]$Canal, $Ordre, $Pris, [bool]$EnPrise)
    $ctx = New-DepContexte $Instance $Dossier $Suivi $Canal $Ordre $Pris $EnPrise
    foreach ($l in @($ctx.Depot)) {
        $x = Find-PilEntree -Suivi $Suivi -Id $l.Id
        if (($null -eq $x) -or ($x.Statut.Length -gt 0)) {          # deja conclu
            if (($null -ne $script:DepCours) -and ($script:DepCours.Id -ceq $l.Id)) { Stop-DepTransfert }
            Set-DepFin $ctx $l $null '' ''
            continue
        }
        try {
            switch ($l.Etat) {
                'attente' { Update-DepAttente $ctx $l $x }
                'recu' { Update-DepPose $ctx $l $x }
                'meme' { Update-DepPose $ctx $l $x }
                'remplacer' {
                    # un passage coupe pendant le remplacement : l'ancien a sa place s'il n'y a plus rien, puis le geste se refait sous les memes controles
                    $prov = Get-DepProvisoire -Instance $Instance.Chemin -Id $l.Id
                    if ((-not [System.IO.File]::Exists($l.Chemin)) -and [System.IO.File]::Exists($l.Extra)) { Move-DepFichier -Source $l.Extra -Cible $l.Chemin }
                    if ([System.IO.File]::Exists($prov)) {
                        $l.Etat = 'recu'
                        $l.Extra = ''
                        Save-DepListe -Dossier $Dossier -Liste $ctx.Depot
                        Update-DepPose $ctx $l $x
                    }
                    elseif (Test-DepContenu -Chemin $l.Chemin -Octets $l.Octets -Sha $l.Sha) { Set-DepFin $ctx $l $x 'fait' (Get-DepTexte 'remplacee') }
                    else { Set-DepFin $ctx $l $x 'echec' (Get-DepTexte 'non-ecrit') }
                }
                'ajout' { Update-DepListeAjout $ctx $l $x }
                'retrait' { Update-DepRetrait $ctx $l $x }
                'ranger' { Update-DepRanger $ctx $l $x }
                default { Set-DepFin $ctx $l $x 'echec' (Get-PilTexte 'muet') }
            }
        }
        catch { Write-PilErreur $_.Exception }
    }
    # un depot ou une suppression au suivi sans sa ligne : le passage a ete coupe entre les deux ecritures
    $change = $false
    foreach ($x in $Suivi) {
        if (($x.Statut.Length -gt 0) -or (-not (Test-DepType $x.Type)) -or ($null -ne (Find-DepLigne -Liste $ctx.Depot -Id $x.Id))) { continue }
        if ($x.Type -ceq 'mission-deposer') { Set-PilResultat -Entree $x -Statut 'echec' -Detail (Get-DepTexte 'non-recu') }
        else { Set-PilResultat -Entree $x -Statut 'echec' -Detail (Get-PilTexte 'muet') }
        $change = $true
    }
    if ($change) { Save-PilSuivi -Dossier $Dossier -Suivi $Suivi }
}

function Close-DepInstance {
    param($Instance, [string]$Dossier, $Suivi, $Retires)
    # la case est decochee : le telechargement s'arrete, rien ne se pose ; ce qui n'est pas joue est rendu " refuse sur le serveur ". La corbeille reste.
    if (($null -ne $script:DepCours) -and ($script:DepCours.Dossier -ceq $Dossier)) { Stop-DepTransfert }
    $ctx = New-DepContexte $Instance $Dossier $Suivi $false $null $null $false
    foreach ($l in @($ctx.Depot)) {
        $x = Find-PilEntree -Suivi $Suivi -Id $l.Id
        if (($null -eq $x) -or ($x.Statut.Length -gt 0)) { Set-DepFin $ctx $l $null '' ''; continue }
        $retire = (@($Retires) -ccontains $l.Id)
        switch ($l.Etat) {
            'ajout' {
                if ($retire) { Remove-DepNeuf $ctx $l; Set-DepFin $ctx $l $x 'refuse' (Get-PilTexte 'refuse-serveur') }
            }
            'retrait' { if ($retire) { Set-DepFin $ctx $l $x 'refuse' (Get-PilTexte 'refuse-serveur') } }
            'ranger' { Set-DepFin $ctx $l $x 'fait' (Get-DepTexte 'gardee') }
            'recu' {
                if (-not [System.IO.File]::Exists((Get-DepProvisoire -Instance $Instance.Chemin -Id $l.Id))) { Remove-DepNeuf $ctx $l }          # pose par un passage coupe
                Set-DepFin $ctx $l $x 'refuse' (Get-PilTexte 'refuse-serveur')
            }
            'remplacer' {
                if ((-not [System.IO.File]::Exists($l.Chemin)) -and [System.IO.File]::Exists($l.Extra)) { try { Move-DepFichier -Source $l.Extra -Cible $l.Chemin } catch { Write-PilErreur $_.Exception } }
                if (Test-DepContenu -Chemin $l.Chemin -Octets $l.Octets -Sha $l.Sha) { Set-DepFin $ctx $l $x 'fait' (Get-DepTexte 'remplacee') }
                else { Set-DepFin $ctx $l $x 'refuse' (Get-PilTexte 'refuse-serveur') }
            }
            default { Set-DepFin $ctx $l $x 'refuse' (Get-PilTexte 'refuse-serveur') }
        }
    }
    foreach ($x in $Suivi) { if (($x.Statut.Length -eq 0) -and (Test-DepType $x.Type) -and ($null -eq (Find-DepLigne -Liste $ctx.Depot -Id $x.Id))) { Set-PilResultat -Entree $x -Statut 'refuse' -Detail (Get-PilTexte 'refuse-serveur') } }
}

function Clear-DepProvisoires {
    param([string]$Instance, [string]$Dossier)
    # au depart d'un passage : les fichiers provisoires d'un passage tue s'en vont ; ceux qui attendent leur pose restent
    if (-not (Test-DepMissions -Instance $Instance)) { return }
    $gardes = @{}
    foreach ($l in (Read-DepListe -Dossier $Dossier)) { if (($l.Etat -ceq 'recu') -or ($l.Etat -ceq 'remplacer')) { $gardes['ReadyRoom-' + $l.Id + '.rrdepot'] = $true } }
    foreach ($f in [System.IO.Directory]::GetFiles((Get-DepMissions -Instance $Instance), 'ReadyRoom-*.rrdepot')) {
        $n = [System.IO.Path]::GetFileName($f)
        if (($n -cmatch '\AReadyRoom-[A-Za-z0-9-]{1,64}\.rrdepot\z') -and (-not $gardes.ContainsKey($n))) { try { [System.IO.File]::Delete($f) } catch { } }
    }
}
