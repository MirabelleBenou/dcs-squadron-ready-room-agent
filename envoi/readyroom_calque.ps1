<#
readyroom_calque.ps1 -- v1.5.0 -- 17 decembre 2026
Le calque Battleground : lire les dessins de DCS Battleground dans la base de DCSServerBot, les convertir et les envoyer a la Ready Room.
Il est charge par '.' (dot-source) par readyroom_envoi.ps1 (la tache planifiee : lecture, conversion, envoi) et par assistant\noyau.ps1
(la verification du dossier et " Essayer la lecture " : lecture et conversion, jamais d'envoi). Ce fichier ne s'execute pas seul.

Ce qu'il fait, a chaque passage et seulement si le calque est active (bg_actif) :
  - cherche dans <bg_dossier> la configuration de Battleground, quel que soit le nom du fichier (les .json du dossier, sans les sous-dossiers : le
    fichier qui porte une cle "database" lisible et un tableau "servers" ; le fichier n'est jamais renomme ni modifie) : la cle "database" (jamais
    copiee, jamais ecrite : ni au journal, ni dans un fichier, ni dans un message) et le tableau "servers" ; le nom du serveur DCS vient de
    <instance>\Config\serverSettings.lua ;
  - lance psql.exe (de l'installation PostgreSQL du serveur) : une transaction READ ONLY, UN SEUL SELECT sur bg_geometry2, bg_missions et
    bg_task ; le mot de passe ne passe que par PGPASSWORD, dans l'environnement du seul processus de psql ;
  - convertit les dessins de la coalition choisie au format dcs-layers-v1 (FORMAT_CALQUE_BATTLEGROUND) et les envoie, un seul calque, en
    POST gzip, a l'adresse de la configuration dont le dernier segment rrlog devient battleground.
  - lit aussi, sur le disque de Battleground, les images de ses dessins (le dossier assets_path_external de sa configuration) : type reconnu aux
    premiers octets, empreinte sha256 ; le calque nomme chaque image par son empreinte ; la Ready Room repond avec les empreintes qu'elle n'a pas
    encore, et l'agent les envoie une par une (POST <adresse du calque>/images, corps = les octets). Une image ne bloque jamais le calque.
Il n'ecrit sur le disque que calque\etat.json (l'heure du dernier 403 ou 404), a cote de l'envoi. Ni le JSON du calque ni la sortie de psql
ne sont jamais ecrits. Une panne ici est une ligne au journal et rien d'autre.

Windows PowerShell 5.1 et PowerShell 7, sans module. ASCII pur (5.1 lit un fichier sans BOM dans la page de code du systeme).
L'appelant fournit Get-ErreurInterne et, pour le journal, $script:CalqueJournal (un bloc qui recoit une ligne de texte).
#>

Add-Type -AssemblyName System.Net.Http

# ------------------------------------------------------------------ les constantes
$script:CalqueDelaiPsqlMs = 30000          # psql : au-dela, le processus est arrete
$script:CalqueSortieMax = 2097152          # 2 Mio : la sortie de psql (limite de ConvertFrom-Json sous 5.1)
$script:CalqueObjetsMax = 2000
$script:CalqueJsonMax = 1048576            # 1 Mio : le JSON envoye
$script:CalqueDelaiEnvoiS = 60
$script:CalqueSuspensionS = 3600           # apres un 403 ou un 404 : plus d'envoi pendant une heure
$script:CalqueLiensMax = 10
$script:CalqueConfigsMax = 100              # les fichiers .json d'un dossier de Battleground regardes (dans l'ordre ordinal de leur nom)
$script:CalqueConfigOctetsMax = 1048576    # 1 Mio : un fichier .json plus gros n'est pas ouvert
$script:CalqueNomsMax = 5                  # plusieurs : au plus 5 noms de fichiers dans une ligne, puis et <n> autres
$script:CalqueTachesMax = 20
$script:CalqueImagesParObjetMax = 10       # images portees par un dessin
$script:CalqueImagesMax = 300              # images distinctes par calque
$script:CalqueImagesLuesMax = 268435456    # 256 Mio lus par passage
$script:CalqueImageOctetsMax = 8388608     # 8 Mio : une image
$script:CalqueImagesEnvoiMax = 33554432    # 32 Mio envoyes par passage
$script:CalqueImagesDelaiS = 120           # 120 s pour toute la boucle d'envoi des images
$script:CalqueReponseMax = 65536           # 64 Kio : le corps lu de la reponse du calque
$script:CalqueImages = $null               # le contexte des images du passage (Get-CalqueLecture)
$script:CalqueReponse = ''                 # le corps de la derniere reponse 200 ou 201 du calque (Send-Calque), '' s'il n'y en a pas
$script:CalqueJournal = $null
$script:CalqueDerniereErreur = ''
$script:CalqueMasques = @()                # ce qu'aucune ligne du journal ne doit porter (le mot de passe lu, pendant le passage)

function Hide-CalqueMasques {
    param([string]$Texte)
    # le texte sans ce que rien ne doit porter : le mot de passe lu (et sa forme encodee), le compte, l'hote et le nom de la base de l'adresse database
    $t = $Texte
    foreach ($m in @($script:CalqueMasques)) {
        if (([string]$m).Length -gt 0) { $t = $t.Replace([string]$m, '***') }
    }
    return $t
}

function Write-CalqueLog {
    param([string]$Texte)
    # une ligne au journal de l'envoi, sans ce que Hide-CalqueMasques retire
    $t = Hide-CalqueMasques $Texte
    if ($null -ne $script:CalqueJournal) { & $script:CalqueJournal $t }
}

function Get-CalqueHeure {
    return [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
}

function New-CalqueResultat {
    param([bool]$Ok, [string]$Code, [string]$Detail)
    # Code : '' si Ok ; sinon coalition | dossier | aucun | plusieurs | serveur | psql | connexion | table | sql | delai | sortie | json | trop | ...
    # Fichier : le nom (seul) du fichier de configuration choisi ; Fichiers : les noms en cause quand le code est plusieurs
    # ServeurNom, ServeurFichier, ServeurCherches : pour le code serveur, le nom lu (jamais un autre contenu de serverSettings.lua), le fichier trouve et les chemins essayes
    return [pscustomobject]@{ Ok = $Ok; Code = $Code; Detail = $Detail; Nom = ''; Compte = ''; Hote = ''; Port = 0; Base = ''; Json = $null; Objets = 0; Ignores = 0; Octets = 0; Serveur = ''; Fichier = ''; Fichiers = @(); ServeurNom = ''; ServeurFichier = ''; ServeurCherches = @(); ImagesEtat = ''; Images = $null; ImagesN = 0; ImagesIgnorees = 0; ImagesMotifs = $null; ImagesLus = [long]0 }
}

# ------------------------------------------------------------------ le JSON de Battleground (lecture) : petits outils
function Get-BgProp {
    param($O, [string]$N)
    if (($null -ne $O) -and ($O -is [System.Management.Automation.PSCustomObject])) {
        $p = $O.PSObject.Properties[$N]
        # la virgule : un tableau d'un seul element ne doit pas se deplier en son element a la sortie de la fonction
        if ($null -ne $p) { return , $p.Value }
    }
    return $null
}

function Get-BgTexte {
    param($V)
    # un texte : $null -> '' ; la marque de garde posee devant les chaines qui ressemblent a une date (voir Protect-BgDates) est retiree
    if ($null -eq $V) { return '' }
    if ($V -is [string]) { return ([string]$V).TrimStart([char]1) }
    if ($V -is [DateTime]) { return ([DateTime]$V).ToString("yyyy-MM-dd'T'HH:mm:ss", [System.Globalization.CultureInfo]::InvariantCulture) }
    if ($V -is [bool]) { if ($V) { return 'true' } else { return 'false' } }
    if (($V -is [double]) -or ($V -is [decimal]) -or ($V -is [single])) { return ([double]$V).ToString('R', [System.Globalization.CultureInfo]::InvariantCulture) }
    if (($V -is [int]) -or ($V -is [long]) -or ($V -is [int16]) -or ($V -is [byte])) { return ([long]$V).ToString([System.Globalization.CultureInfo]::InvariantCulture) }
    return [string]$V
}

function Test-BgNombre {
    param($V)
    return (($V -is [int]) -or ($V -is [long]) -or ($V -is [double]) -or ($V -is [decimal]) -or ($V -is [single]) -or ($V -is [int16]) -or ($V -is [byte]))
}

function ConvertTo-BgNombre {
    param($V)
    # un nombre du JSON, tel quel s'il est entier, sinon en double (5.1 rend un decimal)
    if (($V -is [int]) -or ($V -is [long]) -or ($V -is [int16]) -or ($V -is [byte])) { return $V }
    return [double]$V
}

function Test-BgVrai {
    param($V)
    # la valeur de verite de Python : ce que " if x " en fait
    if ($null -eq $V) { return $false }
    if ($V -is [bool]) { return [bool]$V }
    if ($V -is [string]) { return (([string]$V).Length -gt 0) }
    if (Test-BgNombre $V) { return ([double]$V -ne 0) }
    if ($V -is [System.Array]) { return (@($V).Count -gt 0) }
    return $true
}

function Protect-BgDates {
    param([string]$Texte)
    # PowerShell 7 convertit en date toute valeur JSON qui est, en entier, une date ISO (" 2026-12-12T20:00:00Z ") : le texte d'un dessin ne doit pas changer.
    # On pose une marque (U+0001) devant ces valeurs, Get-BgTexte la retire.
    return [regex]::Replace($Texte, '(?<=[:\[,]\s*)"(\d{4}-\d{2}-\d{2}T[^"\\]*)"', '"\u0001$1"')
}

function Get-BgPaire {
    param($V)
    # [lat, lon] : deux nombres, sinon $null
    if (($null -eq $V) -or ($V -isnot [System.Array])) { return $null }
    $a = @($V)
    if (($a.Count -ne 2) -or (-not (Test-BgNombre $a[0])) -or (-not (Test-BgNombre $a[1]))) { return $null }
    return , @((ConvertTo-BgNombre $a[0]), (ConvertTo-BgNombre $a[1]))
}

# ------------------------------------------------------------------ MGRS -> UTM -> WGS84 (aucune dependance)
$script:MgrsBandes = 'CDEFGHJKLMNPQRSTUVWX'
$script:MgrsNordMin = @(1100000, 2000000, 2800000, 3700000, 4600000, 5500000, 6400000, 7300000, 8200000, 9100000, 0, 800000, 1700000, 2600000, 3500000, 4400000, 5300000, 6200000, 7000000, 7900000)

function ConvertFrom-Mgrs {
    param([string]$Texte)
    # " 37SBV 3847622322 " -> @(latitude, longitude) arrondis a 6 decimales (le centre de la case, comme la bibliotheque mgrs) ; $null si illisible
    # ou polaire (UPS non pris en charge)
    try {
        $s = ([string]$Texte -replace '\s', '').ToUpperInvariant()
        $m = [regex]::Match($s, '\A(?<z>[0-9]{1,2})(?<b>[CDEFGHJKLMNPQRSTUVWX])(?<c>[ABCDEFGHJKLMNPQRSTUVWXYZ])(?<r>[ABCDEFGHJKLMNPQRSTUV])(?<d>(?:[0-9]{2}|[0-9]{4}|[0-9]{6}|[0-9]{8}|[0-9]{10})?)\z')
        if (-not $m.Success) { return $null }
        $zone = [int]$m.Groups['z'].Value
        if (($zone -lt 1) -or ($zone -gt 60)) { return $null }
        $bande = $m.Groups['b'].Value
        $iBande = $script:MgrsBandes.IndexOf($bande)
        $colonne = $m.Groups['c'].Value
        $ligne = $m.Groups['r'].Value
        $chiffres = $m.Groups['d'].Value
        $ensemble = ($zone - 1) % 3
        $lettresColonne = @('ABCDEFGH', 'JKLMNPQR', 'STUVWXYZ')[$ensemble]
        $iCol = $lettresColonne.IndexOf($colonne)
        if ($iCol -lt 0) { return $null }
        $est100 = ($iCol + 1) * 100000.0
        $iLigne = 'ABCDEFGHJKLMNPQRSTUV'.IndexOf($ligne)
        $decalage = 0
        if (($zone % 2) -eq 0) { $decalage = 5 }
        $nord100 = ((($iLigne - $decalage) % 20) + 20) % 20
        $h = [int]($chiffres.Length / 2)
        $pas = [Math]::Pow(10, 5 - $h)
        $est = $pas / 2.0           # le centre de la case, comme la bibliotheque mgrs
        $nord = $pas / 2.0
        if ($h -gt 0) {
            $est += [double]$chiffres.Substring(0, $h) * $pas
            $nord += [double]$chiffres.Substring($h) * $pas
        }
        $E = $est100 + $est
        $N = $nord100 * 100000.0 + $nord
        $min = [double]$script:MgrsNordMin[$iBande]
        while ($N -lt $min) { $N += 2000000.0 }
        $sud = ($iBande -lt 10)         # les bandes C a M : hemisphere sud (fausse origine de 10 000 000 m)
        if ($sud) { $N -= 10000000.0 }
        # UTM inverse, WGS84
        $a = 6378137.0
        $f = 1.0 / 298.257223563
        $k0 = 0.9996
        $e2 = $f * (2.0 - $f)
        $ep2 = $e2 / (1.0 - $e2)
        $x = $E - 500000.0
        $M = $N / $k0
        $mu = $M / ($a * (1.0 - $e2 / 4.0 - 3.0 * $e2 * $e2 / 64.0 - 5.0 * $e2 * $e2 * $e2 / 256.0))
        $e1 = (1.0 - [Math]::Sqrt(1.0 - $e2)) / (1.0 + [Math]::Sqrt(1.0 - $e2))
        $phi1 = $mu + (3.0 * $e1 / 2.0 - 27.0 * [Math]::Pow($e1, 3) / 32.0) * [Math]::Sin(2.0 * $mu) + (21.0 * $e1 * $e1 / 16.0 - 55.0 * [Math]::Pow($e1, 4) / 32.0) * [Math]::Sin(4.0 * $mu) + (151.0 * [Math]::Pow($e1, 3) / 96.0) * [Math]::Sin(6.0 * $mu) + (1097.0 * [Math]::Pow($e1, 4) / 512.0) * [Math]::Sin(8.0 * $mu)
        $sin1 = [Math]::Sin($phi1)
        $cos1 = [Math]::Cos($phi1)
        $tan1 = [Math]::Tan($phi1)
        $N1 = $a / [Math]::Sqrt(1.0 - $e2 * $sin1 * $sin1)
        $T1 = $tan1 * $tan1
        $C1 = $ep2 * $cos1 * $cos1
        $R1 = $a * (1.0 - $e2) / [Math]::Pow(1.0 - $e2 * $sin1 * $sin1, 1.5)
        $D = $x / ($N1 * $k0)
        $lat = $phi1 - ($N1 * $tan1 / $R1) * ($D * $D / 2.0 - (5.0 + 3.0 * $T1 + 10.0 * $C1 - 4.0 * $C1 * $C1 - 9.0 * $ep2) * [Math]::Pow($D, 4) / 24.0 + (61.0 + 90.0 * $T1 + 298.0 * $C1 + 45.0 * $T1 * $T1 - 252.0 * $ep2 - 3.0 * $C1 * $C1) * [Math]::Pow($D, 6) / 720.0)
        $dlon = ($D - (1.0 + 2.0 * $T1 + $C1) * [Math]::Pow($D, 3) / 6.0 + (5.0 - 2.0 * $C1 + 28.0 * $T1 - 3.0 * $C1 * $C1 + 8.0 * $ep2 + 24.0 * $T1 * $T1) * [Math]::Pow($D, 5) / 120.0) / $cos1
        $lon0 = (($zone - 1) * 6 - 180 + 3) * [Math]::PI / 180.0
        $latDeg = $lat * 180.0 / [Math]::PI
        $lonDeg = ($lon0 + $dlon) * 180.0 / [Math]::PI
        if ([double]::IsNaN($latDeg) -or [double]::IsNaN($lonDeg) -or ([Math]::Abs($latDeg) -gt 84.5)) { return $null }
        return , @([Math]::Round($latDeg, 6), [Math]::Round($lonDeg, 6))
    }
    catch { return $null }
}

# ------------------------------------------------------------------ l'heure d'une ligne
function ConvertTo-CalqueHeureUtc {
    param([string]$Texte)
    # le " time " d'une ligne (texte de PostgreSQL : " 2026-12-12 20:05:00 ", " ...00.123+01 ", " ...00+05:30 ") -> AAAA-MM-JJTHH:MM:SSZ ; sans decalage (colonne
    # timestamp) : l'heure locale de la machine ; avec decalage : ce decalage. '' si le texte n'est pas une heure.
    $m = [regex]::Match(([string]$Texte).Trim(), '\A(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:[.,]\d+)?\s*(Z|[+-]\d{2}(?::?\d{2})?(?::?\d{2})?)?\z')
    if (-not $m.Success) { return '' }
    try {
        $dt = New-Object DateTime([int]$m.Groups[1].Value, [int]$m.Groups[2].Value, [int]$m.Groups[3].Value, [int]$m.Groups[4].Value, [int]$m.Groups[5].Value, [int]$m.Groups[6].Value, [System.DateTimeKind]::Unspecified)
        $dec = $m.Groups[7].Value
        if ($dec.Length -eq 0) { $off = [System.TimeZoneInfo]::Local.GetUtcOffset($dt) }
        elseif ($dec -eq 'Z') { $off = [TimeSpan]::Zero }
        else {
            $sg = 1
            if ($dec[0] -eq '-') { $sg = -1 }
            $c = $dec.Substring(1).Replace(':', '')
            $hh = [int]$c.Substring(0, 2)
            $mm = 0
            $ss = 0
            if ($c.Length -ge 4) { $mm = [int]$c.Substring(2, 2) }
            if ($c.Length -ge 6) { $ss = [int]$c.Substring(4, 2) }
            $off = New-Object TimeSpan(($sg * $hh), ($sg * $mm), ($sg * $ss))
        }
        return $dt.Subtract($off).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
    }
    catch { return '' }
}

# ------------------------------------------------------------------ la conversion d'une ligne
function Get-BgPosition {
    param($F, [bool]$CentreD)
    # posPoint (deux nombres), sinon posMGRS converti, sinon center ; CentreD : le centre d'abord (le cercle). $null si rien de lisible.
    $pp = Get-BgPaire (Get-BgProp $F 'posPoint')
    $ce = Get-BgPaire (Get-BgProp $F 'center')
    if ($CentreD -and ($null -ne $ce)) { return , $ce }
    if ($null -ne $pp) { return , $pp }
    $mg = Get-BgTexte (Get-BgProp $F 'posMGRS')
    if ($mg.Trim().Length -gt 0) {
        $ll = ConvertFrom-Mgrs -Texte $mg
        if ($null -ne $ll) { return , $ll }
    }
    if ($null -ne $ce) { return , $ce }
    return $null
}

function Get-BgPoints {
    param($F)
    # la liste des sommets [[lat, lon], ...] (au moins un), sinon $null
    $pts = Get-BgProp $F 'points'
    if (($null -eq $pts) -or ($pts -isnot [System.Array])) { return $null }
    $res = New-Object System.Collections.ArrayList
    foreach ($p in @($pts)) {
        $pr = Get-BgPaire $p
        if ($null -eq $pr) { return $null }
        $null = $res.Add($pr)
    }
    if ($res.Count -eq 0) { return $null }
    return , $res
}

# ------------------------------------------------------------------ C : les images d'un dessin (lues sur le disque, jamais gardees en memoire)
function Get-CalqueImageType {
    param([byte[]]$B, [int]$N)
    # le type d'une image lu aux premiers octets (jamais a l'extension) : image/png, image/jpeg, image/gif, image/webp ; '' sinon
    if (($N -ge 8) -and ($B[0] -eq 0x89) -and ($B[1] -eq 0x50) -and ($B[2] -eq 0x4E) -and ($B[3] -eq 0x47) -and ($B[4] -eq 0x0D) -and ($B[5] -eq 0x0A) -and ($B[6] -eq 0x1A) -and ($B[7] -eq 0x0A)) { return 'image/png' }
    if (($N -ge 3) -and ($B[0] -eq 0xFF) -and ($B[1] -eq 0xD8) -and ($B[2] -eq 0xFF)) { return 'image/jpeg' }
    if (($N -ge 6) -and ($B[0] -eq 0x47) -and ($B[1] -eq 0x49) -and ($B[2] -eq 0x46) -and ($B[3] -eq 0x38) -and (($B[4] -eq 0x37) -or ($B[4] -eq 0x39)) -and ($B[5] -eq 0x61)) { return 'image/gif' }
    if (($N -ge 12) -and ($B[0] -eq 0x52) -and ($B[1] -eq 0x49) -and ($B[2] -eq 0x46) -and ($B[3] -eq 0x46) -and ($B[8] -eq 0x57) -and ($B[9] -eq 0x45) -and ($B[10] -eq 0x42) -and ($B[11] -eq 0x50)) { return 'image/webp' }
    return ''
}

function Read-CalqueImage {
    param([string]$Dossier, [string]$Nom, [bool]$AvecOctets = $false, [long]$Reste = -1)
    # une image locale (C3) : le fichier <Dossier>\<Nom>, relu a chaque appel. Rend { Ok ; Motif ; Sha ; Type ; Taille ; Octets ; Lu }, Motif :
    #   nom (nom refuse : forme, nom reserve de Windows, '..', point final, hors du dossier, lien, repertoire) | absente (inexistante, vide, illisible, verrouillee) | trop (plus de 8 Mio) | type (type refuse) | plafond (la taille depasse $Reste, si $Reste >= 0)
    # Lu : les octets reellement lus, refus compris (les 12 premiers octets d'abord : un type refuse arrete la lecture la). Les octets ne sont rendus qu'avec $AvecOctets ; jamais d'erreur levee.
    $r = [pscustomobject]@{ Ok = $false; Motif = 'absente'; Sha = ''; Type = ''; Taille = [long]0; Octets = $null; Lu = [long]0 }
    try {
        if ((-not [regex]::IsMatch($Nom, '\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\z')) -or $Nom.Contains('..') -or $Nom.EndsWith('.', [System.StringComparison]::Ordinal) `
                -or [regex]::IsMatch($Nom, '\A(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?\z', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)) { $r.Motif = 'nom'; return $r }
        $sep = [System.IO.Path]::DirectorySeparatorChar
        $dos = [System.IO.Path]::GetFullPath($Dossier).TrimEnd($sep, [System.IO.Path]::AltDirectorySeparatorChar)
        $chemin = [System.IO.Path]::Combine($Dossier, $Nom)
        $parent = [System.IO.Path]::GetDirectoryName([System.IO.Path]::GetFullPath($chemin))
        if ($null -eq $parent) { $r.Motif = 'nom'; return $r }
        if (-not [string]::Equals($parent.TrimEnd($sep, [System.IO.Path]::AltDirectorySeparatorChar), $dos, [System.StringComparison]::OrdinalIgnoreCase)) { $r.Motif = 'nom'; return $r }
        if ([System.IO.Directory]::Exists($chemin)) { $r.Motif = 'nom'; return $r }
        $fi = New-Object System.IO.FileInfo($chemin)
        if (-not $fi.Exists) { return $r }
        if (($fi.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { $r.Motif = 'nom'; return $r }
        $len = [long]$fi.Length
        if ($len -le 0) { return $r }
        if ($len -gt $script:CalqueImageOctetsMax) { $r.Motif = 'trop'; return $r }
        if (($Reste -ge 0) -and ($len -gt $Reste)) { $r.Motif = 'plafond'; return $r }
        $buf = New-Object byte[] ([int]$len + 1)
        $lu = 0
        $fs = New-Object System.IO.FileStream($chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete))
        try {
            $type = ''
            $tete = $false
            while ($lu -lt $buf.Length) {
                $voulu = $buf.Length - $lu
                if ((-not $tete) -and ($voulu -gt (12 - $lu))) { $voulu = 12 - $lu }
                $n = $fs.Read($buf, $lu, $voulu)
                if ($n -le 0) { break }
                $lu += $n
                if ((-not $tete) -and (($lu -ge 12) -or ($lu -ge $buf.Length))) {
                    $tete = $true
                    $type = Get-CalqueImageType -B $buf -N $lu
                    if ($type.Length -eq 0) { break }
                }
            }
            if ((-not $tete) -and ($lu -gt 0)) { $type = Get-CalqueImageType -B $buf -N $lu }
        }
        finally { $fs.Dispose() }
        $r.Lu = [long]$lu
        if ($lu -le 0) { return $r }
        if ($type.Length -eq 0) { $r.Motif = 'type'; return $r }
        if ($lu -gt $script:CalqueImageOctetsMax) { $r.Motif = 'trop'; return $r }
        $h = [System.Security.Cryptography.SHA256]::Create()
        try { $brut = $h.ComputeHash($buf, 0, $lu) }
        finally { $h.Dispose() }
        $r.Sha = ([System.BitConverter]::ToString($brut) -replace '-', '').ToLowerInvariant()
        $r.Type = $type
        $r.Taille = [long]$lu
        if ($AvecOctets) {
            if ($lu -ne $buf.Length) { $copie = New-Object byte[] $lu; [System.Array]::Copy($buf, $copie, $lu); $r.Octets = $copie } else { $r.Octets = $buf }
        }
        $r.Ok = $true
        $r.Motif = ''
        return $r
    }
    catch { $r.Ok = $false; $r.Motif = 'absente'; $r.Octets = $null; return $r }
}

function New-CalqueImagesCtx {
    param([string]$Dossier)
    # le contexte des images d'un passage : le dossier (jamais ecrit au journal), son etat (sans | introuvable | ok), la table des images portees
    # (empreinte -> { Dossier ; Nom ; Type ; Taille } : le chemin, pas les octets), les noms deja vus, les octets lus, le compte des refus par motif
    $etat = 'sans'
    if ($Dossier.Length -gt 0) {
        $etat = 'introuvable'
        try { if ([System.IO.Directory]::Exists($Dossier)) { $etat = 'ok' } } catch { $etat = 'introuvable' }
    }
    return @{ Dossier = $Dossier; Etat = $etat; Table = ([ordered]@{}); Noms = @{}; Lus = [long]0; Motifs = @{ nom = 0; absente = 0; trop = 0; type = 0; plafond = 0 } }
}

function Get-CalqueImageNom {
    param($Ctx, [string]$Nom)
    # une image locale par son nom : { Ok ; Sha ; Type } ; un refus est compte une fois par nom et par passage. Plafonds : 256 Mio LUS par passage, refus compris (Lus croit de
    # tout ce que Read-CalqueImage a lu), et 300 empreintes distinctes (teste apres le hachage : une empreinte deja dans la table reste portee)
    if ($Ctx.Noms.ContainsKey($Nom)) { return $Ctx.Noms[$Nom] }
    $reste = [long]($script:CalqueImagesLuesMax - $Ctx.Lus)
    if ($reste -lt 0) { $reste = [long]0 }
    $x = Read-CalqueImage -Dossier $Ctx.Dossier -Nom $Nom -Reste $reste
    $Ctx.Lus = [long]($Ctx.Lus + $x.Lu)
    $motif = [string]$x.Motif
    if ($x.Ok) {
        if ($Ctx.Table.Contains($x.Sha)) { }
        elseif ($Ctx.Table.Count -ge $script:CalqueImagesMax) { $motif = 'plafond' }
        else { $Ctx.Table[$x.Sha] = [pscustomobject]@{ Dossier = $Ctx.Dossier; Nom = $Nom; Type = $x.Type; Taille = $x.Taille } }
    }
    if ($motif.Length -eq 0) { $res = @{ Ok = $true; Sha = $x.Sha; Type = $x.Type } }
    else {
        $Ctx.Motifs[$motif] = [int]$Ctx.Motifs[$motif] + 1
        $res = @{ Ok = $false; Sha = ''; Type = '' }
    }
    $Ctx.Noms[$Nom] = $res
    return $res
}

function Add-BgImagesLiens {
    param($O, $F)
    # C1, C2 : screenshot (un tableau) lu dans l'ordre ; $CURRENT_SERV/files/<nom> : une image locale ; https:// : un lien (10 au plus) ; le reste : ignore
    # links : toujours sur un recon, sinon s'il y en a un ; images : seulement s'il y en a une (10 au plus, sans doublon d'empreinte)
    $liens = New-Object System.Collections.ArrayList
    $imgs = New-Object System.Collections.ArrayList
    $vus = @{}
    $ctx = $script:CalqueImages
    $sc = Get-BgProp $F 'screenshot'
    if ($sc -is [System.Array]) {
        foreach ($u in @($sc)) {
            if ($u -isnot [string]) { continue }
            $us = ([string]$u).TrimStart([char]1)
            if ($us.StartsWith('$CURRENT_SERV/files/', [System.StringComparison]::Ordinal)) {
                if (($null -ne $ctx) -and ($ctx.Etat -ceq 'ok') -and ($imgs.Count -lt $script:CalqueImagesParObjetMax)) {
                    $x = Get-CalqueImageNom -Ctx $ctx -Nom ($us.Substring('$CURRENT_SERV/files/'.Length))
                    if ($x.Ok -and (-not $vus.ContainsKey($x.Sha))) {
                        $vus[$x.Sha] = $true
                        $im = [ordered]@{}
                        $im['sha256'] = $x.Sha
                        $im['type'] = $x.Type
                        $null = $imgs.Add($im)
                    }
                }
            }
            elseif ($us.StartsWith('https://', [System.StringComparison]::Ordinal)) {
                if ($liens.Count -lt $script:CalqueLiensMax) { $null = $liens.Add($us) }
            }
        }
    }
    if ((($O['type'] -ceq 'point') -and ($O['kind'] -ceq 'recon')) -or ($liens.Count -gt 0)) { $O['links'] = $liens }
    if ($imgs.Count -gt 0) { $O['images'] = $imgs }
}

function ConvertTo-BgObjet {
    param($Ligne, [string]$Cote, $Taches)
    # une ligne de bg_geometry2 ou de bg_missions -> l'objet du calque, ou :
    #   $null          ecartee (autre coalition, cachee, side absent ou autre) : non comptee
    #   'ignore'       illisible (type inconnu, position ou points manquants, rayon non numerique) : sautee et comptee
    $d = Get-BgProp $Ligne 'data'
    if ($d -is [string]) {
        try { $d = ConvertFrom-Json -InputObject (Protect-BgDates $d) } catch { $d = $null }
    }
    $f = Get-BgProp $d 'fields'
    if ($null -eq $f) { return $null }
    $side = Get-BgProp $f 'side'
    if (($side -isnot [string]) -or ([string]$side -cne $Cote)) { return $null }
    if (Test-BgVrai (Get-BgProp $f 'hidden')) { return $null }
    $t = Get-BgTexte (Get-BgProp $f 'type')
    $id = Get-BgProp $Ligne 'id'
    if (-not (Test-BgNombre $id)) { return 'ignore' }
    $couleur = (Get-BgTexte (Get-BgProp $f 'color'))
    if ($null -eq (Get-BgProp $f 'color')) { $couleur = '#000000' }
    $couleur = $couleur.ToLowerInvariant()
    $auteur = Get-BgProp $d 'author'
    $lignes = New-Object System.Collections.ArrayList
    $desc = Get-BgProp $f 'description'
    if ($desc -is [System.Array]) {
        foreach ($x in @($desc)) { $tx = Get-BgTexte $x; if ((Test-BgVrai $x) -and ($tx.Length -gt 0)) { $null = $lignes.Add($tx) } }
    }
    elseif (Test-BgVrai $desc) { $null = $lignes.Add((Get-BgTexte $desc)) }
    $o = [ordered]@{}
    $o['id'] = 'bg-' + (Get-BgTexte $id)
    $o['name'] = (Get-BgTexte (Get-BgProp $d 'title'))
    $o['author'] = (Get-BgTexte (Get-BgProp $auteur 'name'))
    $o['note'] = ($lignes.ToArray() -join "`n")
    $o['time'] = (ConvertTo-CalqueHeureUtc (Get-BgTexte (Get-BgProp $Ligne 'time')))
    if (($t -ceq 'markpoint') -or ($t -ceq 'recon') -or ($t -ceq 'quest')) {
        $pos = Get-BgPosition -F $f -CentreD $false
        if ($null -eq $pos) { return 'ignore' }
        $o['type'] = 'point'
        $o['lat'] = $pos[0]
        $o['lon'] = $pos[1]
        if ($t -ceq 'markpoint') { $o['kind'] = 'other' } elseif ($t -ceq 'recon') { $o['kind'] = 'recon' } else { $o['kind'] = 'mission' }
        $o['color'] = $couleur
        if ($t -ceq 'quest') {
            $tl = New-Object System.Collections.ArrayList
            foreach ($k in @($Taches)) {
                if ($tl.Count -ge $script:CalqueTachesMax) { break }
                $kd = Get-BgProp $k 'data'
                if ($kd -is [string]) { try { $kd = ConvertFrom-Json -InputObject (Protect-BgDates $kd) } catch { $kd = $null } }
                $kf = Get-BgProp $kd 'fields'
                $slots = Get-BgProp $kf 'max_flight'
                if (-not (Test-BgNombre $slots)) { $slots = 0 } else { $slots = ConvertTo-BgNombre $slots }
                $kn = New-Object System.Collections.ArrayList
                $kdesc = Get-BgProp $kf 'description'
                if ($kdesc -is [System.Array]) { foreach ($x in @($kdesc)) { $null = $kn.Add((Get-BgTexte $x)) } }
                $tk = [ordered]@{}
                $tk['title'] = (Get-BgTexte (Get-BgProp $kd 'title'))
                $tk['slots'] = $slots
                $tk['note'] = ($kn.ToArray() -join "`n")
                $tk['status'] = (Get-BgTexte (Get-BgProp $kf 'status'))
                $null = $tl.Add($tk)
            }
            $o['tasks'] = $tl
        }
        Add-BgImagesLiens -O $o -F $f
        return $o
    }
    if ($t -ceq 'circle') {
        $pos = Get-BgPosition -F $f -CentreD $true
        if ($null -eq $pos) { return 'ignore' }
        $r = Get-BgProp $f 'radius'
        if (-not (Test-BgNombre $r)) { return 'ignore' }
        $o['type'] = 'circle'
        $o['lat'] = $pos[0]
        $o['lon'] = $pos[1]
        $o['radiusNm'] = [Math]::Round(([double]$r) / 1852.0, 2)
        $o['filled'] = $false
        $o['color'] = $couleur
        $o['showName'] = $true
        Add-BgImagesLiens -O $o -F $f
        return $o
    }
    if (($t -ceq 'zone') -or ($t -ceq 'waypoints') -or ($t -ceq 'line') -or ($t -ceq 'border')) {
        $pts = Get-BgPoints -F $f
        if ($null -eq $pts) { return 'ignore' }
        $o['type'] = 'zone'
        $o['kind'] = 'lines'
        $o['points'] = $pts
        if ($t -ceq 'zone') {
            $o['closed'] = $true
            $o['filled'] = $true
            $o['fillOpacity'] = 0.3
            $o['color'] = $couleur
            Add-BgImagesLiens -O $o -F $f
            return $o
        }
        $o['closed'] = $false
        $o['filled'] = $false
        $o['color'] = $couleur
        if ($t -ceq 'border') { $o['dash'] = 'dash' } else { $o['dash'] = 'solid' }
        if ($t -ceq 'waypoints') { $o['lineWidth'] = 3 } else { $o['lineWidth'] = 2 }
        if (($t -ceq 'waypoints') -and (Test-BgVrai (Get-BgProp $f 'pointNames'))) {
            $noms = New-Object System.Collections.ArrayList
            $pn = Get-BgProp $f 'pointNames'
            if ($pn -is [System.Array]) { foreach ($x in @($pn)) { $null = $noms.Add((Get-BgTexte $x)) } }
            $o['labels'] = $noms
        }
        Add-BgImagesLiens -O $o -F $f
        return $o
    }
    return 'ignore'
}

# ------------------------------------------------------------------ le JSON qu'on envoie (ecriture)
function ConvertTo-CalqueChaineJson {
    param([string]$S)
    $sb = New-Object System.Text.StringBuilder
    $null = $sb.Append('"')
    foreach ($c in $S.ToCharArray()) {
        $n = [int]$c
        if ($c -eq '"') { $null = $sb.Append('\"') }
        elseif ($c -eq '\') { $null = $sb.Append('\\') }
        elseif ($n -eq 10) { $null = $sb.Append('\n') }
        elseif ($n -eq 13) { $null = $sb.Append('\r') }
        elseif ($n -eq 9) { $null = $sb.Append('\t') }
        elseif (($n -lt 32) -or ($n -eq 0x2028) -or ($n -eq 0x2029)) { $null = $sb.Append('\u').Append($n.ToString('x4')) }
        else { $null = $sb.Append($c) }
    }
    $null = $sb.Append('"')
    return $sb.ToString()
}

function ConvertTo-CalqueJson {
    param($V)
    # un serialiseur a nous (le meme texte sous 5.1 et sous 7) : objets ordonnes, tableaux, textes, nombres, booleens, null
    if ($null -eq $V) { return 'null' }
    if ($V -is [string]) { return (ConvertTo-CalqueChaineJson ([string]$V)) }
    if ($V -is [bool]) { if ($V) { return 'true' } else { return 'false' } }
    if (($V -is [int]) -or ($V -is [long]) -or ($V -is [int16]) -or ($V -is [byte])) { return ([long]$V).ToString([System.Globalization.CultureInfo]::InvariantCulture) }
    if (($V -is [double]) -or ($V -is [decimal]) -or ($V -is [single])) {
        $d = [double]$V
        if ([double]::IsNaN($d) -or [double]::IsInfinity($d)) { return 'null' }
        return $d.ToString('R', [System.Globalization.CultureInfo]::InvariantCulture)
    }
    if ($V -is [System.Collections.IDictionary]) {
        $parts = New-Object System.Collections.ArrayList
        foreach ($k in @($V.Keys)) { $null = $parts.Add((ConvertTo-CalqueChaineJson ([string]$k)) + ':' + (ConvertTo-CalqueJson $V[$k])) }
        return '{' + ($parts.ToArray() -join ',') + '}'
    }
    if ($V -is [System.Collections.IEnumerable]) {
        $parts = New-Object System.Collections.ArrayList
        foreach ($x in $V) { $null = $parts.Add((ConvertTo-CalqueJson $x)) }
        return '[' + ($parts.ToArray() -join ',') + ']'
    }
    return (ConvertTo-CalqueChaineJson ([string]$V))
}

# ------------------------------------------------------------------ B2 : la configuration de Battleground (le .json du dossier), le nom du serveur DCS
function ConvertFrom-BgAdresseBase {
    param([string]$Adresse)
    # postgres://<compte>:<mot de passe>@<hote>:<port>/<base> -> { Compte ; Mdp ; Hote ; Port ; Base } (elements decodes de l'encodage pourcent, port 5432 par
    # defaut) ; $null si l'adresse n'a pas cette forme. Rien de cette adresse ne va ailleurs que dans le resultat.
    $m = [regex]::Match($Adresse.Trim(), '\Apostgres(?:ql)?://(?<u>[^:@/]+)(?::(?<p>.*))?@(?<h>\[[^\]]+\]|[^:/?#@]+)(?::(?<port>[0-9]{1,5}))?/(?<db>[^?#]+)(?:[?#].*)?\z')
    if (-not $m.Success) { return $null }
    try {
        $compte = [System.Uri]::UnescapeDataString($m.Groups['u'].Value)
        $mdp = [System.Uri]::UnescapeDataString($m.Groups['p'].Value)
        $hote = $m.Groups['h'].Value
        if ($hote.StartsWith('[')) { $hote = $hote.Substring(1, $hote.Length - 2) }
        $base = [System.Uri]::UnescapeDataString($m.Groups['db'].Value)
        $port = 5432
        if ($m.Groups['port'].Value.Length -gt 0) { $port = [int]$m.Groups['port'].Value }
    }
    catch { return $null }
    if (($port -lt 1) -or ($port -gt 65535)) { return $null }
    # rien qui change la lecture de la ligne de commande de psql (un nom de base " a=b " serait pris pour une chaine de connexion)
    if (($compte.Length -eq 0) -or ($base.Length -eq 0) -or ($hote.Length -eq 0)) { return $null }
    if (($compte -match '[\x00-\x1F"]') -or ($base -match '[\x00-\x1F"=\s]') -or ($hote -notmatch '\A[A-Za-z0-9._:%-]+\z') -or ($mdp -match '[\x00-\x1F]')) { return $null }
    if (($compte.StartsWith('-')) -or ($base.StartsWith('-')) -or ($hote.StartsWith('-')) -or ($base -match '\Apostgres')) { return $null }
    return [pscustomobject]@{ Compte = $compte; Mdp = $mdp; Hote = $hote; Port = $port; Base = $base }
}

function Join-BgNoms {
    param([string[]]$Noms, [string]$Autres = 'et {0} autres')
    # les noms de fichiers d'une ligne (journal ou assistant) : cinq au plus, separes par une virgule, puis $Autres ({0} : le nombre des autres) s'il y en a davantage
    $liste = @($Noms)
    $gardes = New-Object System.Collections.ArrayList
    for ($i = 0; ($i -lt $liste.Count) -and ($i -lt $script:CalqueNomsMax); $i++) { $null = $gardes.Add([string]$liste[$i]) }
    $t = ($gardes.ToArray() -join ', ')
    if ($liste.Count -gt $script:CalqueNomsMax) { $t += ' ' + [string]::Format([System.Globalization.CultureInfo]::InvariantCulture, $Autres, ($liste.Count - $script:CalqueNomsMax)) }
    return $t
}

function Test-BgCheminImages {
    param([string]$Chemin, [bool]$Windows)
    # le dossier des images est un chemin absolu : sous Windows, une lettre de lecteur (D:\ ou D:/) ou un partage \\hote\partage (l'hote de la forme [A-Za-z0-9][A-Za-z0-9.-]* : jamais \\?\ ni \\.\) ; ailleurs, une barre oblique en tete
    if ($Windows) {
        if ([regex]::IsMatch($Chemin, '\A[A-Za-z]:[\\/]')) { return $true }
        $m = [regex]::Match($Chemin, '\A\\\\([^\\/]+)[\\/]([^\\/]+)')
        if (-not $m.Success) { return $false }
        return [regex]::IsMatch($m.Groups[1].Value, '\A[A-Za-z0-9][A-Za-z0-9.-]*\z')
    }
    return $Chemin.StartsWith('/')
}

function Read-BgConfigFichier {
    param([string]$Chemin, [string]$Nom)
    # un fichier .json : { Fichier (son nom, tel que donne) ; Compte ; Mdp ; Hote ; Port ; Base ; Serveurs (les dcsname) } s'il a la forme d'une configuration de Battleground (un objet JSON dont "database" est
    # une adresse postgres lisible par ConvertFrom-BgAdresseBase et dont "servers" est une liste) ; $null sinon (illisible, trop gros, hors forme, incomplet). Jamais d'erreur levee.
    try {
        $fi = New-Object System.IO.FileInfo($Chemin)
        if ((-not $fi.Exists) -or ($fi.Length -gt $script:CalqueConfigOctetsMax)) { return $null }
        $texte = [System.IO.File]::ReadAllText($Chemin, (New-Object System.Text.UTF8Encoding($false)))
        if ($texte.Length -gt $script:CalqueConfigOctetsMax) { return $null }
        # un objet JSON : ConvertFrom-Json deplie un tableau a un seul element en cet element, donc la forme se lit sur le texte
        if (-not [regex]::IsMatch($texte, '\A\s*\{')) { return $null }
        $c = ConvertFrom-Json -InputObject $texte
    }
    catch { return $null }
    $texte = $null
    if (($null -eq $c) -or ($c -isnot [System.Management.Automation.PSCustomObject])) { return $null }
    $adr = Get-BgProp $c 'database'
    $sv = Get-BgProp $c 'servers'
    if (($adr -isnot [string]) -or ($sv -isnot [System.Array])) { return $null }
    $b = ConvertFrom-BgAdresseBase -Adresse ([string]$adr)
    $adr = $null
    if ($null -eq $b) { return $null }
    $noms = New-Object System.Collections.ArrayList
    foreach ($s in @($sv)) {
        $n = Get-BgProp $s 'dcsname'
        if ($n -is [string]) { $null = $noms.Add([string]$n) }
    }
    # assets_path_external : le dossier des images de Battleground, un chemin absolu (lecteur ou partage reseau sous Windows, barre oblique ailleurs) ; sinon '' (pas de dossier d'images)
    $img = ''
    $ap = Get-BgProp $c 'assets_path_external'
    if ($ap -is [string]) {
        $ap = ([string]$ap).Trim()
        if (($ap.Length -gt 0) -and (Test-BgCheminImages -Chemin $ap -Windows ([System.IO.Path]::DirectorySeparatorChar -eq '\')) -and [System.IO.Path]::IsPathRooted($ap)) { $img = $ap }
    }
    return [pscustomobject]@{ Fichier = $Nom; Compte = $b.Compte; Mdp = $b.Mdp; Hote = $b.Hote; Port = $b.Port; Base = $b.Base; Serveurs = @($noms.ToArray()); DossierImages = $img }
}

function Read-BgConfig {
    param([string]$Dossier, [bool]$AvecMdp = $true, [string]$NomServeur = '')
    # cherche la configuration de Battleground dans <Dossier>, quel que soit le nom du fichier : les fichiers dont le nom finit par .json (casse ignoree), sans les sous-dossiers, dans
    # l'ordre ordinal de leur nom, 100 au plus ; un fichier de plus de 1 Mio n'est pas ouvert ; est valide celui que Read-BgConfigFichier accepte. Le choix :
    #   un seul valide : lui ; plusieurs : ceux dont servers[].dcsname contient $NomServeur (le nom du serveur DCS de cette instance, quand il est connu) s'il en reste, puis,
    #   s'il en reste plusieurs, le premier si tous donnent la meme base (compte, hote, port, base, mot de passe), sinon le code plusieurs (jamais une base au hasard).
    # Rend { Ok ; Code ('' | dossier | aucun | plusieurs) ; Fichier (le nom seul) ; Fichiers (les noms en cause, pour plusieurs) ; Compte ; Hote ; Port ; Base ; Mdp ('' sans AvecMdp) ; Serveurs (les dcsname) }.
    # Le mot de passe d'un fichier ecarte n'est garde nulle part, pas meme dans le resultat.
    $res = [pscustomobject]@{ Ok = $false; Code = 'dossier'; Fichier = ''; Fichiers = @(); Compte = ''; Hote = ''; Port = 0; Base = ''; Mdp = ''; Serveurs = @(); DossierImages = '' }
    if ([string]::IsNullOrEmpty($Dossier)) { return $res }
    $noms = New-Object 'System.Collections.Generic.List[string]'
    try {
        if (-not [System.IO.Directory]::Exists($Dossier)) { return $res }
        foreach ($chemin in [System.IO.Directory]::GetFiles($Dossier)) {
            $nom = [System.IO.Path]::GetFileName([string]$chemin)
            if ($nom.EndsWith('.json', [System.StringComparison]::OrdinalIgnoreCase)) { $noms.Add($nom) }
        }
    }
    catch { return $res }
    $res.Code = 'aucun'
    $noms.Sort([System.StringComparer]::Ordinal)
    $valides = New-Object System.Collections.ArrayList
    $vus = 0
    foreach ($nom in $noms) {
        if ($vus -ge $script:CalqueConfigsMax) { break }
        $vus++
        $v = Read-BgConfigFichier -Chemin ([System.IO.Path]::Combine($Dossier, $nom)) -Nom $nom
        if ($null -ne $v) { $null = $valides.Add($v) }
    }
    if ($valides.Count -eq 0) { return $res }
    $choix = @($valides.ToArray())
    if (($choix.Count -gt 1) -and (-not [string]::IsNullOrEmpty($NomServeur))) {
        $nomme = New-Object System.Collections.ArrayList
        foreach ($v in $choix) {
            foreach ($s in @($v.Serveurs)) {
                if ([string]::Equals([string]$s, $NomServeur, [System.StringComparison]::Ordinal)) { $null = $nomme.Add($v); break }
            }
        }
        if ($nomme.Count -gt 0) { $choix = @($nomme.ToArray()) }
    }
    $choisi = $choix[0]
    if ($choix.Count -gt 1) {
        $meme = $true
        for ($i = 1; $i -lt $choix.Count; $i++) {
            $a = $choix[$i]
            if (($a.Compte -cne $choisi.Compte) -or ($a.Hote -cne $choisi.Hote) -or ($a.Port -ne $choisi.Port) -or ($a.Base -cne $choisi.Base) -or ($a.Mdp -cne $choisi.Mdp)) { $meme = $false; break }
        }
        if (-not $meme) {
            $res.Code = 'plusieurs'
            $res.Fichiers = @($choix | ForEach-Object { [string]$_.Fichier })
            foreach ($v in $valides) { $v.Mdp = '' }
            return $res
        }
    }
    $res.Fichier = [string]$choisi.Fichier
    $res.Serveurs = @($choisi.Serveurs)
    $res.Compte = $choisi.Compte
    $res.Hote = $choisi.Hote
    $res.Port = $choisi.Port
    $res.Base = $choisi.Base
    $res.DossierImages = [string]$choisi.DossierImages
    if ($AvecMdp) { $res.Mdp = $choisi.Mdp }
    foreach ($v in $valides) { $v.Mdp = '' }
    $res.Ok = $true
    $res.Code = ''
    return $res
}

function Get-LuaChaine {
    param([string]$Valeur)
    # le contenu d'une chaine Lua entre guillemets : \" \\ \n (et \r \t \') decodes
    $sb = New-Object System.Text.StringBuilder
    $i = 0
    while ($i -lt $Valeur.Length) {
        $c = $Valeur[$i]
        if (($c -eq '\') -and (($i + 1) -lt $Valeur.Length)) {
            $n = $Valeur[$i + 1]
            if ($n -ceq 'n') { $null = $sb.Append("`n") }
            elseif ($n -ceq 'r') { $null = $sb.Append("`r") }
            elseif ($n -ceq 't') { $null = $sb.Append("`t") }
            elseif (($n -eq '"') -or ($n -eq '\') -or ($n -eq "'")) { $null = $sb.Append($n) }
            else { $null = $sb.Append($c).Append($n) }
            $i += 2
        }
        else { $null = $sb.Append($c); $i++ }
    }
    return $sb.ToString()
}

function Read-LuaNomCfg {
    param([string]$Texte)
    # B1/B2 : la valeur de la cle name AU PREMIER NIVEAU de la table affectee a cfg, sous l'une des deux formes : ["name"] = "..." (DCS) ou name = "..." (DCSServerBot).
    # Un parcours qui tient la profondeur des accolades en sautant les chaines ("..." et '...') et les commentaires (-- jusqu'a la fin de la ligne ; --[[ ]] et --[==[ ]==]) ;
    # pas d'evaluation Lua. Rend la valeur DECODEE, ou $null si le texte n'en porte pas.
    $t = [string]$Texte
    $n = $t.Length
    $i = 0
    $prof = 0
    $dansCfg = $false
    $debutElt = $false   # vrai quand le dernier signe significatif est { , ou ; (un element de table peut commencer ici)
    while ($i -lt $n) {
        $c = $t[$i]
        # les commentaires
        if (($c -ceq '-') -and (($i + 1) -lt $n) -and ($t[$i + 1] -ceq '-')) {
            $j = $i + 2
            $fin = -1
            $m = [regex]::Match($t.Substring($j), '\A\[(=*)\[')
            if ($m.Success) {
                $f = $t.IndexOf((']' + $m.Groups[1].Value + ']'), ($j + $m.Length), [System.StringComparison]::Ordinal)
                if ($f -ge 0) { $fin = $f + $m.Groups[1].Value.Length + 2 } else { $fin = $n }
            }
            else {
                $f = $t.IndexOf("`n", $j, [System.StringComparison]::Ordinal)
                if ($f -ge 0) { $fin = $f + 1 } else { $fin = $n }
            }
            $i = $fin
            continue
        }
        # les chaines
        if (($c -ceq '"') -or ($c -ceq "'")) {
            $j = $i + 1
            while ($j -lt $n) {
                $d = $t[$j]
                if ($d -ceq '\') { $j += 2; continue }
                if ($d -ceq $c) { break }
                $j++
            }
            $i = $j + 1
            $debutElt = $false
            continue
        }
        if ([char]::IsWhiteSpace($c)) { $i++; continue }
        # les chaines longues [[ ... ]] et [==[ ... ]==]
        if ($c -ceq '[') {
            $m = [regex]::Match($t.Substring($i), '\A\[(=*)\[')
            if ($m.Success) {
                $f = $t.IndexOf((']' + $m.Groups[1].Value + ']'), ($i + $m.Length), [System.StringComparison]::Ordinal)
                if ($f -ge 0) { $i = $f + $m.Groups[1].Value.Length + 2 } else { $i = $n }
                $debutElt = $false
                continue
            }
            if ($dansCfg -and ($prof -eq 1) -and $debutElt) {
                $m = [regex]::Match($t.Substring($i), '\A\[\s*"name"\s*\]\s*=(?!=)\s*"((?:[^"\\]|\\.)*)"')
                if ($m.Success) { return (Get-LuaChaine $m.Groups[1].Value) }
            }
            $debutElt = $false
            $i++
            continue
        }
        if (($c -ceq '{') -or ($c -ceq '}') -or ($c -ceq ',') -or ($c -ceq ';')) {
            if ($c -ceq '{') { if ($dansCfg) { $prof++ } }
            elseif ($c -ceq '}') {
                if ($dansCfg) {
                    $prof--
                    if ($prof -eq 0) { return $null }   # la table cfg est fermee : plus de nom a chercher
                }
            }
            $debutElt = (($c -ceq '{') -or ($c -ceq ',') -or ($c -ceq ';'))
            $i++
            continue
        }
        # un identifiant
        if (([char]::IsLetter($c)) -or ($c -ceq '_')) {
            $j = $i + 1
            while (($j -lt $n) -and (([char]::IsLetterOrDigit($t[$j])) -or ($t[$j] -ceq '_'))) { $j++ }
            $id = $t.Substring($i, $j - $i)
            if ((-not $dansCfg) -and ($id -ceq 'cfg')) {
                $m = [regex]::Match($t.Substring($j), '\A\s*=(?!=)\s*\{')
                if ($m.Success) {
                    $dansCfg = $true
                    $prof = 1
                    $debutElt = $true
                    $i = $j + $m.Length
                    continue
                }
            }
            elseif ($dansCfg -and ($prof -eq 1) -and $debutElt -and ($id -ceq 'name')) {
                $m = [regex]::Match($t.Substring($j), '\A\s*=(?!=)\s*"((?:[^"\\]|\\.)*)"')
                if ($m.Success) { return (Get-LuaChaine $m.Groups[1].Value) }
            }
            $debutElt = $false
            $i = $j
            continue
        }
        $debutElt = $false
        $i++
    }
    return $null
}

function Get-CalqueNomServeurDcs {
    param([string[]]$Candidats)
    # le nom du serveur DCS : <dossier>\Config\serverSettings.lua, la cle name au premier niveau de cfg, sous la forme de DCS (["name"] = "...") ou celle de DCSServerBot (name = "...") ;
    # le premier dossier de la liste qui a ce fichier. rend { Ok ; Nom ; Fichier ; Motif ; Cherches } ; Cherches : les chemins essayes, dans l'ordre.
    # le motif (absent, illisible, sans nom) n'est jamais un contenu du fichier ; le mot de passe du serveur qu'il porte ne sort pas d'ici
    $cherches = New-Object System.Collections.ArrayList
    foreach ($d in @($Candidats)) {
        if ([string]::IsNullOrEmpty($d)) { continue }
        $f = [System.IO.Path]::Combine($d, 'Config', 'serverSettings.lua')
        $null = $cherches.Add($f)
        try {
            if (-not [System.IO.File]::Exists($f)) { continue }
            $t = [System.IO.File]::ReadAllText($f, (New-Object System.Text.UTF8Encoding($false)))
        }
        catch { return [pscustomobject]@{ Ok = $false; Nom = ''; Fichier = $f; Motif = 'illisible'; Cherches = @($cherches.ToArray()) } }
        $nom = $null
        try { $nom = Read-LuaNomCfg -Texte $t }
        catch { $nom = $null }
        $t = $null
        if ($null -eq $nom) { return [pscustomobject]@{ Ok = $false; Nom = ''; Fichier = $f; Motif = 'sans nom'; Cherches = @($cherches.ToArray()) } }
        return [pscustomobject]@{ Ok = $true; Nom = [string]$nom; Fichier = $f; Motif = ''; Cherches = @($cherches.ToArray()) }
    }
    return [pscustomobject]@{ Ok = $false; Nom = ''; Fichier = ''; Motif = 'absent'; Cherches = @($cherches.ToArray()) }
}

function Get-CalqueInstanceDeDossier {
    param([string]$Dossier)
    # <instance> dans <instance>\Logs\ReadyRoom (le dossier de la configuration) ; '' si le dossier n'a pas cette forme
    $m = [regex]::Match(([string]$Dossier).TrimEnd('\', '/'), '\A(?<inst>.+)[\\/]Logs[\\/]ReadyRoom\z', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    if ($m.Success) { return $m.Groups['inst'].Value }
    return ''
}

function Get-CalqueCandidatsServeur {
    param([string]$Dossier, [string]$SavedGames)
    # les dossiers ou chercher Config\serverSettings.lua : l'instance de la configuration, puis la racine Saved Games reglee
    $r = New-Object System.Collections.ArrayList
    $i = Get-CalqueInstanceDeDossier -Dossier $Dossier
    if ($i.Length -gt 0) { $null = $r.Add($i) }
    if (-not [string]::IsNullOrEmpty($SavedGames)) { $null = $r.Add($SavedGames) }
    return @($r.ToArray())
}

# ------------------------------------------------------------------ B3 : psql
function Get-CalqueInstallationsRegistre {
    # les installations PostgreSQL du registre : @{ Nom ; Base ; Version } ; vide si le registre ne se lit pas (le banc remplace cette fonction)
    $res = New-Object System.Collections.ArrayList
    try {
        $hk = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
        $k = $hk.OpenSubKey('SOFTWARE\PostgreSQL\Installations')
        if ($null -eq $k) { return @() }
        foreach ($nom in $k.GetSubKeyNames()) {
            $sub = $k.OpenSubKey($nom)
            if ($null -eq $sub) { continue }
            $bd = $sub.GetValue('Base Directory')
            $v = $sub.GetValue('Version')
            if ($bd -is [string]) { $null = $res.Add([pscustomobject]@{ Nom = [string]$nom; Base = [string]$bd; Version = [string]$v }) }
        }
    }
    catch { return @() }
    return @($res.ToArray())
}

function Get-CalqueVersionInstallation {
    param($Inst)
    # le numero d'une installation : sa valeur " Version " (16.4), a defaut le nombre qui termine son nom (postgresql-x64-16)
    $v = [string]$Inst.Version
    $m = [regex]::Match($v, '\A(\d+)(?:\.(\d+))?')
    if (-not $m.Success) { $m = [regex]::Match([string]$Inst.Nom, '(\d+)(?:\.(\d+))?\z') }
    if (-not $m.Success) { return [double]0 }
    $mineur = 0
    if ($m.Groups[2].Success) { $mineur = [int]$m.Groups[2].Value }
    return ([double][int]$m.Groups[1].Value + ($mineur / 1000.0))
}

function Find-CalquePsql {
    param([string]$Configure)
    # bg_psql s'il est regle (le fichier doit exister), sinon le registre (HKLM\SOFTWARE\PostgreSQL\Installations, " Base Directory ", bin\psql.exe, la version la plus haute) ;
    # '' s'il est introuvable
    if (-not [string]::IsNullOrEmpty($Configure)) {
        if ([System.IO.File]::Exists($Configure)) { return $Configure }
        return ''
    }
    $inst = @(Get-CalqueInstallationsRegistre | Sort-Object -Property @{ Expression = { Get-CalqueVersionInstallation $_ }; Descending = $true })
    foreach ($i in $inst) {
        $p = [System.IO.Path]::Combine([string]$i.Base, 'bin', 'psql.exe')
        if ([System.IO.File]::Exists($p)) { return $p }
    }
    return ''
}

function ConvertTo-ArgumentProcessus {
    param([string]$A)
    # un argument de ligne de commande, entre guillemets si besoin
    if (($A.Length -gt 0) -and ($A -notmatch '[\s"]')) { return $A }
    return ('"' + ($A -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"')
}

function Get-CalqueSql {
    # LA requete : une transaction READ ONLY, un seul SELECT (trois tableaux : bg_geometry2, bg_missions, bg_task), rien d'autre. Le nom du serveur
    # arrive par -v srv=<hexa de son UTF-8>, cite par :'srv' : il n'est jamais concatene au texte SQL.
    return @"
BEGIN TRANSACTION READ ONLY;
SELECT json_build_object(
  'geometry', COALESCE((SELECT json_agg(json_build_object('id', g.id, 'time', g.time::text, 'data', g.data) ORDER BY g.id) FROM bg_geometry2 g WHERE g.server_name = convert_from(decode(:'srv', 'hex'), 'UTF8')), '[]'::json),
  'missions', COALESCE((SELECT json_agg(json_build_object('id', m.id, 'time', m.time::text, 'data', m.data) ORDER BY m.id) FROM bg_missions m WHERE m.server_name = convert_from(decode(:'srv', 'hex'), 'UTF8')), '[]'::json),
  'tasks', COALESCE((SELECT json_agg(json_build_object('id', t.id, 'id_mission', t.id_mission, 'data', t.data) ORDER BY t.id) FROM bg_task t WHERE t.id_mission IN (SELECT m2.id FROM bg_missions m2 WHERE m2.server_name = convert_from(decode(:'srv', 'hex'), 'UTF8'))), '[]'::json)
);
COMMIT;

"@
}

function ConvertTo-HexaUtf8 {
    param([string]$Texte)
    $sb = New-Object System.Text.StringBuilder
    foreach ($o in (New-Object System.Text.UTF8Encoding($false)).GetBytes($Texte)) { $null = $sb.Append($o.ToString('x2')) }
    return $sb.ToString()
}

function Invoke-CalquePsql {
    param([string]$Psql, $Base, [string]$NomServeur)
    # lance psql (ProcessStartInfo : aucun shell, sans fenetre), le mot de passe dans PGPASSWORD du seul processus de psql ;
    # rend { Ok ; Code ; Detail ; Sortie }. Detail : la premiere ligne de l'erreur de psql (200 caracteres au plus, le mot de passe masque).
    $res = [pscustomobject]@{ Ok = $false; Code = 'psql'; Detail = ''; Sortie = '' }
    $p = $null
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $Psql
        $args2 = @('-X', '-w', '-q', '-A', '-t', '-v', 'ON_ERROR_STOP=1', '-v', ('srv=' + (ConvertTo-HexaUtf8 $NomServeur)), '-h', [string]$Base.Hote, '-p', [string]$Base.Port, '-U', [string]$Base.Compte, '-d', [string]$Base.Base)
        $psi.Arguments = (@($args2 | ForEach-Object { ConvertTo-ArgumentProcessus ([string]$_) }) -join ' ')
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        $psi.StandardOutputEncoding = $utf8
        $psi.StandardErrorEncoding = $utf8
        $psi.EnvironmentVariables['PGPASSWORD'] = [string]$Base.Mdp
        $psi.EnvironmentVariables['PGCLIENTENCODING'] = 'UTF8'
        $psi.EnvironmentVariables['PGCONNECT_TIMEOUT'] = '10'
        $psi.EnvironmentVariables['PGOPTIONS'] = '-c default_transaction_read_only=on'
        $p = New-Object System.Diagnostics.Process
        $p.StartInfo = $psi
        $null = $p.Start()
    }
    catch {
        $res.Detail = 'psql ne demarre pas'
        return $res
    }
    $tampOut = New-Object byte[] 65536
    $tampErr = New-Object byte[] 8192
    $msOut = New-Object System.IO.MemoryStream
    $msErr = New-Object System.IO.MemoryStream
    $trop = $false
    $delai = $false
    try {
        try {
            $sql = (New-Object System.Text.UTF8Encoding($false)).GetBytes((Get-CalqueSql))
            $in = $p.StandardInput.BaseStream
            $in.Write($sql, 0, $sql.Length)
            $in.Flush()
            $in.Dispose()
        }
        catch { }
        $so = $p.StandardOutput.BaseStream
        $se = $p.StandardError.BaseStream
        $tOut = $so.ReadAsync($tampOut, 0, $tampOut.Length)
        $tErr = $se.ReadAsync($tampErr, 0, $tampErr.Length)
        $fin = [DateTime]::UtcNow.AddMilliseconds($script:CalqueDelaiPsqlMs)
        $okOut = $true
        $okErr = $true
        while ($okOut -or $okErr) {
            if ([DateTime]::UtcNow -ge $fin) { $delai = $true; break }
            $attendre = New-Object 'System.Collections.Generic.List[System.Threading.Tasks.Task]'
            if ($okOut) { $attendre.Add($tOut) }
            if ($okErr) { $attendre.Add($tErr) }
            $null = [System.Threading.Tasks.Task]::WaitAny($attendre.ToArray(), 100)
            if ($okOut -and $tOut.IsCompleted) {
                $n = 0
                if (-not $tOut.IsFaulted) { $n = [int]$tOut.Result }
                if ($n -le 0) { $okOut = $false }
                else {
                    $msOut.Write($tampOut, 0, $n)
                    if ($msOut.Length -gt $script:CalqueSortieMax) { $trop = $true; break }
                    $tOut = $so.ReadAsync($tampOut, 0, $tampOut.Length)
                }
            }
            if ($okErr -and $tErr.IsCompleted) {
                $n = 0
                if (-not $tErr.IsFaulted) { $n = [int]$tErr.Result }
                if ($n -le 0) { $okErr = $false }
                else {
                    if ($msErr.Length -lt 65536) { $msErr.Write($tampErr, 0, $n) }
                    $tErr = $se.ReadAsync($tampErr, 0, $tampErr.Length)
                }
            }
        }
        if ($delai -or $trop) {
            try { $p.Kill() } catch { }
            try { $null = $p.WaitForExit(5000) } catch { }
        }
        else {
            if (-not $p.WaitForExit(5000)) { try { $p.Kill() } catch { }; $delai = $true }
        }
        if ($delai) { $res.Code = 'delai'; $res.Detail = 'psql ne rend pas la main (arrete apres 30 s)'; return $res }
        if ($trop) { $res.Code = 'sortie'; $res.Detail = 'sortie de psql de plus de 2 Mio'; return $res }
        $code = $p.ExitCode
        $err = $utf8.GetString($msErr.ToArray())
        if ($code -ne 0) {
            $l1 = ''
            foreach ($l in ($err -split "`n")) { if ($l.Trim().Length -gt 0) { $l1 = $l.Trim(); break } }
            if ([string]$Base.Mdp -ne '') { $l1 = $l1.Replace([string]$Base.Mdp, '***').Replace([System.Uri]::EscapeDataString([string]$Base.Mdp), '***') }
            if ($l1.Length -gt 200) { $l1 = $l1.Substring(0, 200) }
            $res.Detail = $l1
            if (($l1 -match '(?i)does not exist|n''existe pas') -and ($l1 -match '(?i)relation|table')) { $res.Code = 'table' }
            elseif ($l1 -match '(?i)^psql: error|connection|could not|FATAL|authentication|password|timeout|refused') { $res.Code = 'connexion' }
            else { $res.Code = 'sql' }
            return $res
        }
        $res.Sortie = $utf8.GetString($msOut.ToArray())
        $res.Ok = $true
        $res.Code = ''
        return $res
    }
    catch {
        $res.Code = 'psql'
        $res.Detail = 'lecture de la sortie de psql impossible'
        try { if (-not $p.HasExited) { $p.Kill() } } catch { }
        return $res
    }
    finally {
        if ($null -ne $p) { try { $p.Dispose() } catch { } }
        $msOut.Dispose()
        $msErr.Dispose()
    }
}

# ------------------------------------------------------------------ B2 a B4 : lire et convertir (sans rien envoyer)
function Get-CalqueLecture {
    param($Cfg, [string]$Cote, [string[]]$Candidats, [bool]$GarderMasques = $false)
    # $Cfg : BgDossier, BgPsql. $Cote : blue | red. $Candidats : les dossiers ou chercher serverSettings.lua.
    # rend { Ok ; Code ; Detail ; Json (texte) ; Objets ; Ignores ; Serveur ; Octets ; Fichier (le nom du fichier de configuration choisi) ; Fichiers (les noms en cause pour plusieurs) }. Le mot de passe est ajoute aux masques du journal pendant l'appel.
    $res = New-CalqueResultat $false 'aucun' ''
    if (($Cote -cne 'blue') -and ($Cote -cne 'red')) { $res.Code = 'coalition'; return $res }
    # le nom du serveur DCS d'abord : il aide a choisir entre plusieurs fichiers de configuration (il ne porte aucun secret)
    $sv = Get-CalqueNomServeurDcs -Candidats $Candidats
    $nomConnu = ''
    if ($sv.Ok) { $nomConnu = [string]$sv.Nom }
    $bg = Read-BgConfig -Dossier $Cfg.BgDossier -AvecMdp $true -NomServeur $nomConnu
    if (-not $bg.Ok) {
        $res.Code = $bg.Code
        $res.Fichiers = @($bg.Fichiers)
        if ($bg.Code -ceq 'plusieurs') { $res.Detail = (Join-BgNoms -Noms @($bg.Fichiers)) }
        return $res
    }
    $res.Fichier = [string]$bg.Fichier
    $mdp = [string]$bg.Mdp
    # le mot de passe d'abord (le plus long avant le plus court : la forme encodee, puis le texte), puis les trois autres morceaux de l'adresse
    $masques = New-Object System.Collections.ArrayList
    if (([string]$bg.DossierImages).Length -ge 3) { $null = $masques.Add([string]$bg.DossierImages) }      # le dossier des images : jamais au journal
    $null = $masques.Add([System.Uri]::EscapeDataString($mdp))
    $null = $masques.Add($mdp)
    foreach ($morceau in @([string]$bg.Compte, [string]$bg.Hote, [string]$bg.Base)) { if ($morceau.Length -ge 3) { $null = $masques.Add($morceau) } }
    $script:CalqueMasques = @($masques.ToArray())
    $res.Compte = $bg.Compte
    $res.Hote = $bg.Hote
    $res.Port = $bg.Port
    $res.Base = $bg.Base
    $script:CalqueImages = New-CalqueImagesCtx -Dossier ([string]$bg.DossierImages)
    try {
        $res.ServeurFichier = [string]$sv.Fichier
        $res.ServeurCherches = @($sv.Cherches)
        if (-not $sv.Ok) { $res.Code = 'serveur'; $res.Detail = $sv.Motif; return $res }
        $nom = $sv.Nom
        $trouve = $false
        foreach ($n in @($bg.Serveurs)) { if ([string]::Equals([string]$n, $nom, [System.StringComparison]::Ordinal)) { $trouve = $true; break } }
        if (-not $trouve) { $res.Code = 'serveur'; $res.Detail = 'absent de servers'; $res.ServeurNom = $nom; return $res }
        $res.Serveur = $nom
        $psql = Find-CalquePsql -Configure ([string]$Cfg.BgPsql)
        if ($psql.Length -eq 0) { $res.Code = 'psql'; $res.Detail = 'psql introuvable'; return $res }
        $r = Invoke-CalquePsql -Psql $psql -Base $bg -NomServeur $nom
        if (-not $r.Ok) { $res.Code = $r.Code; $res.Detail = (Hide-CalqueMasques ([string]$r.Detail)); return $res }
        $lecture = $r.Sortie
        $r = $null
        $heure = Get-CalqueHeure
        try { $racine = ConvertFrom-Json -InputObject (Protect-BgDates $lecture) }
        catch { $res.Code = 'json'; $res.Detail = 'sortie de psql illisible'; return $res }
        $lecture = $null
        if (($null -eq $racine) -or ($racine -isnot [System.Management.Automation.PSCustomObject])) { $res.Code = 'json'; $res.Detail = 'sortie de psql illisible'; return $res }
        $geo = Get-BgProp $racine 'geometry'
        $mis = Get-BgProp $racine 'missions'
        $tac = Get-BgProp $racine 'tasks'
        if ($geo -isnot [System.Array]) { $geo = @() }
        if ($mis -isnot [System.Array]) { $mis = @() }
        if ($tac -isnot [System.Array]) { $tac = @() }
        $parMission = @{}
        foreach ($t in $tac) {
            $im = Get-BgProp $t 'id_mission'
            if ($null -eq $im) { continue }
            $cle = Get-BgTexte $im
            if (-not $parMission.ContainsKey($cle)) { $parMission[$cle] = New-Object System.Collections.ArrayList }
            $null = $parMission[$cle].Add($t)
        }
        $items = New-Object System.Collections.ArrayList
        $ignores = 0
        foreach ($ligne in $geo) {
            if ($null -eq $ligne) { continue }
            $o = ConvertTo-BgObjet -Ligne $ligne -Cote $Cote -Taches @()
            if ($null -eq $o) { continue }
            if (($o -is [string]) -and ($o -ceq 'ignore')) { $ignores++; continue }
            $null = $items.Add($o)
        }
        foreach ($ligne in $mis) {
            if ($null -eq $ligne) { continue }
            $cle = Get-BgTexte (Get-BgProp $ligne 'id')
            $tl = @()
            if ($parMission.ContainsKey($cle)) { $tl = @($parMission[$cle].ToArray()) }
            $o = ConvertTo-BgObjet -Ligne $ligne -Cote $Cote -Taches $tl
            if ($null -eq $o) { continue }
            if (($o -is [string]) -and ($o -ceq 'ignore')) { $ignores++; continue }
            $null = $items.Add($o)
        }
        $res.Objets = $items.Count
        $res.Ignores = $ignores
        $ci = $script:CalqueImages
        $res.ImagesEtat = [string]$ci.Etat
        $res.Images = $ci.Table
        $res.ImagesN = $ci.Table.Count
        $res.ImagesMotifs = $ci.Motifs
        $res.ImagesLus = [long]$ci.Lus
        $res.ImagesIgnorees = [int]$ci.Motifs['nom'] + [int]$ci.Motifs['absente'] + [int]$ci.Motifs['trop'] + [int]$ci.Motifs['type'] + [int]$ci.Motifs['plafond']
        if ($items.Count -gt $script:CalqueObjetsMax) { $res.Code = 'trop'; $res.Detail = ('plus de ' + $script:CalqueObjetsMax + ' objets (' + $items.Count + ')'); return $res }
        $calque = [ordered]@{}
        $calque['id'] = 'battleground-' + $nom
        $calque['name'] = 'Battleground ' + [string][char]0x00B7 + ' ' + $nom
        $calque['visible'] = $true
        $src = [ordered]@{}
        $src['kind'] = 'battleground'
        $src['server'] = $nom
        $src['updated'] = $heure
        $calque['source'] = $src
        $calque['items'] = $items
        $corps = [ordered]@{}
        $corps['format'] = 'dcs-layers-v1'
        $corps['layers'] = @(, $calque)
        $json = ConvertTo-CalqueJson $corps
        $octets = (New-Object System.Text.UTF8Encoding($false)).GetByteCount($json)
        $res.Octets = $octets
        if ($octets -gt $script:CalqueJsonMax) { $res.Code = 'trop'; $res.Detail = ('plus de 1 Mio de JSON (' + $octets + ' octets)'); return $res }
        $res.Json = $json
        $res.Ok = $true
        $res.Code = ''
        return $res
    }
    finally {
        $script:CalqueImages = $null
        if (-not $GarderMasques) { $script:CalqueMasques = @() }
    }
}

# ------------------------------------------------------------------ B5, B6 : l'envoi
function Get-CalqueAdresse {
    param([string]$AdresseRrlog)
    # le dernier segment " rrlog " devient " battleground " (meme hote, meme chemin) ; $null si l'adresse n'a pas cette forme
    if (($AdresseRrlog.IndexOf('?') -ge 0) -or ($AdresseRrlog.IndexOf('#') -ge 0)) { return $null }
    $m = [regex]::Match($AdresseRrlog, '\A(.*/)rrlog/?\z')
    if (-not $m.Success) { return $null }
    return ($m.Groups[1].Value + 'battleground')
}

function Get-CalqueSha256 {
    param([byte[]]$Octets)
    $h = [System.Security.Cryptography.SHA256]::Create()
    try { $brut = $h.ComputeHash($Octets) }
    finally { $h.Dispose() }
    return ([System.BitConverter]::ToString($brut) -replace '-', '').ToLowerInvariant()
}

function ConvertTo-CalqueGzip {
    param([byte[]]$Octets)
    $ms = New-Object System.IO.MemoryStream
    $gz = New-Object System.IO.Compression.GZipStream($ms, [System.IO.Compression.CompressionMode]::Compress, $true)
    try { $gz.Write($Octets, 0, $Octets.Length) }
    finally { $gz.Dispose() }
    $res = $ms.ToArray()
    $ms.Dispose()
    return , $res
}

function Get-CalqueVersionAgent {
    param([string]$Paquet)
    # " RRA-V1.4.0 " : la version de maj.json du paquet (la meme que celle du GET de version), '' si elle ne se lit pas
    try {
        $f = [System.IO.Path]::Combine($Paquet, 'maj.json')
        if (-not [System.IO.File]::Exists($f)) { return '' }
        $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($f, (New-Object System.Text.UTF8Encoding($false))))
        $v = Get-BgProp $o 'version'
        if (($v -is [string]) -and ([regex]::IsMatch([string]$v, '\ARRA-V[0-9]+\.[0-9]+\.[0-9]+\z'))) { return [string]$v }
    }
    catch { }
    return ''
}

function New-CalqueClient {
    # le client du calque et de ses images : pas de redirection suivie, 60 s par requete
    $h = New-Object System.Net.Http.HttpClientHandler
    $h.AllowAutoRedirect = $false
    $c = New-Object System.Net.Http.HttpClient($h)
    $c.Timeout = [TimeSpan]::FromSeconds($script:CalqueDelaiEnvoiS)
    return $c
}

function Invoke-CalqueRequete {
    param($Client, $Req)
    # le seul appel reseau du module (le calque et ses images) : rend la reponse (les en-tetes seuls sont lus ici ; le corps du calque l'est par Read-CalqueCorps) ; l'appelant l'elimine
    return $Client.SendAsync($Req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
}

function Set-CalqueEntetesAgent {
    param($Req, $Cfg, [string]$Version)
    $null = $Req.Headers.TryAddWithoutValidation('Authorization', 'Bearer ' + $Cfg.Jeton)
    if ($Version.Length -gt 0) { $null = $Req.Headers.TryAddWithoutValidation('X-RR-Agent-Version', $Version) }
    $null = $Req.Headers.TryAddWithoutValidation('X-RR-Agent-Mode', [string]$Cfg.MajMode)
    $pil = '0'
    if ($Cfg.MajPilotage) { $pil = '1' }
    $null = $Req.Headers.TryAddWithoutValidation('X-RR-Agent-Pilotage', $pil)
    $Req.Headers.ExpectContinue = $false
}

function Read-CalqueCorps {
    param($Rep)
    # le corps d'une reponse, 64 Kio au plus, lu sous un delai reel de 60 s pour tout le corps (chaque lecture est une tache attendue au plus le temps restant : le jeton
    # d'annulation n'est pas honore sous .NET Framework) ; une taille annoncee de plus de 64 Kio, un delai depasse ou une erreur : '' (comme une reponse sans liste)
    try {
        $annonce = $Rep.Content.Headers.ContentLength
        if (($null -ne $annonce) -and ([long]$annonce -gt $script:CalqueReponseMax)) { return '' }
        $chrono = [System.Diagnostics.Stopwatch]::StartNew()
        $flux = $Rep.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        try {
            $buf = New-Object byte[] ($script:CalqueReponseMax + 1)
            $lu = 0
            while ($lu -lt $buf.Length) {
                $reste = [int]($script:CalqueDelaiEnvoiS * 1000 - $chrono.ElapsedMilliseconds)
                if ($reste -le 0) { return '' }
                $t = $flux.ReadAsync($buf, $lu, $buf.Length - $lu)
                if (-not $t.Wait($reste)) { return '' }
                $n = [int]$t.Result
                if ($n -le 0) { break }
                $lu += $n
            }
        }
        finally { $flux.Dispose() }
        if ($lu -gt $script:CalqueReponseMax) { return '' }
        return (New-Object System.Text.UTF8Encoding($false)).GetString($buf, 0, $lu)
    }
    catch { return '' }
}

function Send-Calque {
    param($Cfg, [string]$Adresse, [string]$Json, [int]$Ignores, [string]$Version, [int]$ImagesIgnorees = 0)
    # un POST ; rend le code HTTP, ou 0 si aucune reponse (connexion refusee, coupee, delai de 60 s...) ; $script:CalqueDerniereErreur dit pourquoi ;
    # sur 200 et 201, $script:CalqueReponse porte le corps de la reponse (64 Kio au plus, '' sinon)
    $req = $null
    $client = $null
    $script:CalqueReponse = ''
    try {
        $octets = (New-Object System.Text.UTF8Encoding($false)).GetBytes($Json)
        $sha = Get-CalqueSha256 -Octets $octets
        $gz = ConvertTo-CalqueGzip -Octets $octets
        $client = New-CalqueClient
        $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Post, $Adresse)
        $null = $req.Headers.TryAddWithoutValidation('X-RR-Sha256', $sha)
        $null = $req.Headers.TryAddWithoutValidation('X-RR-Calque-Ignores', [string]$Ignores)
        $null = $req.Headers.TryAddWithoutValidation('X-RR-Calque-Images-Ignorees', [string]$ImagesIgnorees)
        Set-CalqueEntetesAgent -Req $req -Cfg $Cfg -Version $Version
        $contenu = [System.Net.Http.ByteArrayContent]::new([byte[]]$gz)
        $contenu.Headers.ContentType = New-Object System.Net.Http.Headers.MediaTypeHeaderValue('application/json')
        $contenu.Headers.ContentType.CharSet = 'utf-8'
        $contenu.Headers.ContentEncoding.Add('gzip')
        $req.Content = $contenu
        $rep = Invoke-CalqueRequete -Client $client -Req $req
        try {
            $code = [int]$rep.StatusCode
            if (($code -eq 200) -or ($code -eq 201)) { $script:CalqueReponse = Read-CalqueCorps -Rep $rep }
            return $code
        }
        finally { $rep.Dispose() }
    }
    catch {
        $e = Get-ErreurInterne -Ex $_.Exception
        $script:CalqueDerniereErreur = $e.GetType().Name
        return 0
    }
    finally {
        if ($null -ne $req) { $req.Dispose() }
        if ($null -ne $client) { $client.Dispose() }
    }
}

# ------------------------------------------------------------------ E : les images que la Ready Room demande
function Get-CalqueManquantes {
    param([string]$Corps, $Table)
    # E1 : le corps de la reponse du calque : un objet JSON dont images_manquantes est un tableau d'empreintes (64 hexadecimaux minuscules) ; on garde celles de la table du
    # passage, sans doublon, dans l'ordre du calque. Corps vide, autre forme, cle absente : aucune ; une entree hors forme : ignoree.
    $res = New-Object System.Collections.ArrayList
    $Corps = $Corps.TrimStart([char]0xFEFF)
    if (($Corps.Length -eq 0) -or ($null -eq $Table)) { return , $res }
    try {
        if (-not [regex]::IsMatch($Corps, '\A\s*\{')) { return , $res }
        $o = ConvertFrom-Json -InputObject $Corps
    }
    catch { return , $res }
    if (($null -eq $o) -or ($o -isnot [System.Management.Automation.PSCustomObject])) { return , $res }
    $l = Get-BgProp $o 'images_manquantes'
    if ($l -isnot [System.Array]) { return , $res }
    $demande = @{}
    foreach ($x in @($l)) {
        if (($x -is [string]) -and [regex]::IsMatch([string]$x, '\A[0-9a-f]{64}\z')) { $demande[[string]$x] = $true }
    }
    foreach ($k in @($Table.Keys)) {
        if ($demande.ContainsKey([string]$k)) { $null = $res.Add([string]$k) }
    }
    return , $res
}

function Send-CalqueImages {
    param($Cfg, [string]$Adresse, $Table, $Cles, [string]$Version)
    # E2 a E4 : chaque image retenue, dans l'ordre : relue (memes controles), non envoyee si l'empreinte a change ; un POST, corps = les octets bruts.
    # 201 gardee, 200 deja la : on continue ; 413 et 422 : sautee, on continue ; 401, 403, 404, aucune reponse, 5xx, autre : la boucle s'arrete.
    # Plafonds : 32 Mio envoyes, 120 s pour toute la boucle. Rend { Envoyees ; Octets ; Deja ; Refusees ; Changees ; Restantes ; Arret }.
    $r = [pscustomobject]@{ Envoyees = 0; Octets = [long]0; Deja = 0; Refusees = 0; Changees = 0; Restantes = 0; Arret = '' }
    $total = @($Cles).Count
    $transmis = [long]0
    $client = $null
    $chrono = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $client = New-CalqueClient
        foreach ($sha in @($Cles)) {
            if ($chrono.Elapsed.TotalSeconds -ge $script:CalqueImagesDelaiS) { $r.Arret = 'plafond de 120 s'; break }
            $e = $Table[[string]$sha]
            $x = Read-CalqueImage -Dossier ([string]$e.Dossier) -Nom ([string]$e.Nom) -AvecOctets $true
            if ((-not $x.Ok) -or ($x.Sha -cne [string]$sha)) { $r.Changees++; continue }
            if (($transmis + $x.Taille) -gt $script:CalqueImagesEnvoiMax) { $r.Arret = 'plafond de 32 Mio'; break }
            $req = $null
            $code = 0
            try {
                $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Post, $Adresse)
                $null = $req.Headers.TryAddWithoutValidation('X-RR-Sha256', [string]$sha)
                Set-CalqueEntetesAgent -Req $req -Cfg $Cfg -Version $Version
                $contenu = [System.Net.Http.ByteArrayContent]::new([byte[]]$x.Octets)
                $contenu.Headers.ContentType = New-Object System.Net.Http.Headers.MediaTypeHeaderValue([string]$x.Type)
                $req.Content = $contenu
                $rep = Invoke-CalqueRequete -Client $client -Req $req
                try { $code = [int]$rep.StatusCode }
                finally { $rep.Dispose() }
            }
            catch {
                $code = 0
                $r.Arret = 'aucune reponse (' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ')'
            }
            finally { if ($null -ne $req) { $req.Dispose() } }
            if ($code -eq 0) { break }
            if ($code -eq 201) { $r.Envoyees++; $r.Octets = [long]($r.Octets + $x.Taille); $transmis = [long]($transmis + $x.Taille) }
            elseif ($code -eq 200) { $r.Deja++; $transmis = [long]($transmis + $x.Taille) }
            elseif (($code -eq 413) -or ($code -eq 422)) { $r.Refusees++; $transmis = [long]($transmis + $x.Taille) }
            else { $r.Arret = [string]$code; break }
        }
    }
    catch { $r.Arret = 'aucune reponse (' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ')' }
    finally { if ($null -ne $client) { $client.Dispose() } }
    $r.Restantes = $total - ($r.Envoyees + $r.Deja + $r.Refusees + $r.Changees)
    return $r
}

# ------------------------------------------------------------------ B6 : l'heure du dernier 403 ou 404, seul etat du calque sur disque
function Get-CalqueFichierEtat {
    param([string]$Dossier)
    return [System.IO.Path]::Combine($Dossier, 'etat.json')
}

function Read-CalqueEtat {
    param([string]$Dossier)
    # l'heure (UTC) du dernier 403 ou 404, ou $null (fichier absent ou illisible : pas d'attente)
    try {
        $f = Get-CalqueFichierEtat -Dossier $Dossier
        if (-not [System.IO.File]::Exists($f)) { return $null }
        $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($f, (New-Object System.Text.UTF8Encoding($false))))
        $v = Get-BgProp $o 'refus'
        $t = [DateTime]::MinValue
        if ($v -is [DateTime]) { return ([DateTime]$v).ToUniversalTime() }
        if (($v -is [string]) -and [DateTime]::TryParse([string]$v, [System.Globalization.CultureInfo]::InvariantCulture, ([System.Globalization.DateTimeStyles]::AdjustToUniversal -bor [System.Globalization.DateTimeStyles]::AssumeUniversal), [ref]$t)) { return $t }
    }
    catch { }
    return $null
}

function Save-CalqueEtat {
    param([string]$Dossier, [string]$Heure)
    # ecriture a cote puis renommage ; une erreur est dite au journal, jamais levee
    try {
        $null = [System.IO.Directory]::CreateDirectory($Dossier)
        $f = Get-CalqueFichierEtat -Dossier $Dossier
        $tmp = $f + '.tmp'
        [System.IO.File]::WriteAllBytes($tmp, (New-Object System.Text.UTF8Encoding($false)).GetBytes('{"refus":"' + $Heure + '"}' + "`n"))
        if ([System.IO.File]::Exists($f)) { [System.IO.File]::Replace($tmp, $f, [NullString]::Value) }
        else { [System.IO.File]::Move($tmp, $f) }
    }
    catch { Write-CalqueLog ('etat du calque non ecrit : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name) }
}

# ------------------------------------------------------------------ l'entree de l'envoi : apres les .rrlog, avant la mise a jour
function Get-CalqueMotif {
    param([string]$Code, [string]$Detail)
    switch ($Code) {
        'coalition' { return 'bg_coalition absente ou hors forme (blue ou red) : rien ne part' }
        'dossier' { return 'dossier de Battleground illisible : rien ne part' }
        'aucun' { return 'aucune configuration de Battleground dans ce dossier (un fichier .json avec database et servers) : rien ne part' }
        'plusieurs' { return ('plusieurs configurations de Battleground pour des bases differentes : ' + $Detail + ' : rien ne part') }
        'serveur' { return ('serveur DCS : ' + $Detail + ' : rien ne part') }
        'psql' { return ($Detail + ' : rien ne part') }
        'connexion' { return ('base : connexion impossible (' + $Detail + ') : rien ne part') }
        'table' { return ('base : table absente (' + $Detail + ') : rien ne part') }
        'sql' { return ('base : erreur de lecture (' + $Detail + ') : rien ne part') }
        'delai' { return ($Detail + ' : rien ne part') }
        'sortie' { return ($Detail + ' : rien ne part') }
        'json' { return ($Detail + ' : rien ne part') }
        'trop' { return ($Detail + ' : rien ne part') }
        default { return ('lecture impossible (' + $Code + ') : rien ne part') }
    }
}

function Invoke-Calque {
    param($Cfg, [string]$Paquet, [string]$DossierEtat)
    # Cfg : Adresse, Jeton, Dossier, SavedGames, MajMode, MajPilotage, BgActif, BgDossier, BgCoalition, BgPsql. Une ligne au journal par fait ; jamais une erreur levee.
    try {
        if (-not $Cfg.BgActif) { return }
        # B6 : un 403 ou un 404 de moins d'une heure : plus d'envoi du calque
        $dernier = Read-CalqueEtat -Dossier $DossierEtat
        if ($null -ne $dernier) {
            $ecoule = ([DateTime]::UtcNow - $dernier).TotalSeconds
            if (($ecoule -ge 0) -and ($ecoule -lt $script:CalqueSuspensionS)) { return }   # la suspension est dite une fois, a la reponse 403 ou 404
        }
        if (($Cfg.BgCoalition -cne 'blue') -and ($Cfg.BgCoalition -cne 'red')) { Write-CalqueLog (Get-CalqueMotif 'coalition' ''); return }
        $adresse = Get-CalqueAdresse -AdresseRrlog $Cfg.Adresse
        if ($null -eq $adresse) { Write-CalqueLog 'adresse sans /rrlog final : rien ne part'; return }
        $cand = Get-CalqueCandidatsServeur -Dossier $Cfg.Dossier -SavedGames $Cfg.SavedGames
        $lec = Get-CalqueLecture -Cfg $Cfg -Cote $Cfg.BgCoalition -Candidats $cand -GarderMasques $true
        if (-not $lec.Ok) { Write-CalqueLog (Get-CalqueMotif $lec.Code $lec.Detail); return }
        $version = Get-CalqueVersionAgent -Paquet $Paquet
        # D3, B2 : ce qui est dit des images, sans chemin ni nom de fichier
        if ($lec.ImagesEtat -ceq 'sans') { Write-CalqueLog 'images : pas de dossier d images dans la configuration' }
        elseif ($lec.ImagesEtat -ceq 'introuvable') { Write-CalqueLog 'images : dossier d images introuvable' }
        elseif (($lec.ImagesN -gt 0) -or ($lec.ImagesIgnorees -gt 0)) {
            $t = 'images : ' + [string]$lec.ImagesN + ' images, ' + [string]$lec.ImagesIgnorees + ' ignorees'
            if ($lec.ImagesIgnorees -gt 0) {
                $mo = New-Object System.Collections.ArrayList
                foreach ($m in @(@('nom', 'nom refuse'), @('absente', 'absente'), @('trop', 'trop grosse'), @('type', 'type refuse'), @('plafond', 'au-dela du plafond'))) {
                    $c = [int]$lec.ImagesMotifs[$m[0]]
                    if ($c -gt 0) { $null = $mo.Add($m[1] + ' : ' + [string]$c) }
                }
                $t = $t + ' (' + ($mo.ToArray() -join ', ') + ')'
            }
            Write-CalqueLog $t
        }
        $code = Send-Calque -Cfg $Cfg -Adresse $adresse -Json $lec.Json -Ignores $lec.Ignores -Version $version -ImagesIgnorees $lec.ImagesIgnorees
        $lec.Json = $null
        $n = [string]$lec.Objets + ' objets, ' + [string]$lec.Ignores + ' ignores'
        if (($code -eq 201) -or ($code -eq 200)) {
            if ($code -eq 201) { Write-CalqueLog ('envoye 201 : ' + $n) } else { Write-CalqueLog ('envoye 200 (inchange) : ' + $n) }
            # E1 a E5 : les images que la Ready Room demande (une App qui ne demande rien n'en recoit aucune)
            if ($lec.ImagesN -gt 0) {
                $cles = @((Get-CalqueManquantes -Corps $script:CalqueReponse -Table $lec.Images).ToArray())
                if ($cles.Count -gt 0) {
                    $ri = Send-CalqueImages -Cfg $Cfg -Adresse ($adresse + '/images') -Table $lec.Images -Cles $cles -Version $version
                    $mio = ([double]$ri.Octets / 1048576.0).ToString('0.0', [System.Globalization.CultureInfo]::InvariantCulture)
                    $t = 'images envoyees : ' + [string]$ri.Envoyees + ' (' + $mio + ' Mio), deja la : ' + [string]$ri.Deja + ', refusees : ' + [string]$ri.Refusees + ', changees : ' + [string]$ri.Changees + ', restantes : ' + [string]$ri.Restantes
                    if ($ri.Arret.Length -gt 0) { $t = $t + ', arret : ' + $ri.Arret }
                    Write-CalqueLog $t
                }
            }
        }
        elseif ($code -eq 401) { Write-CalqueLog 'jeton refuse 401 : le calque ne part pas' }
        elseif (($code -eq 403) -or ($code -eq 404)) {
            Save-CalqueEtat -Dossier $DossierEtat -Heure (Get-CalqueHeure)
            if ($code -eq 403) { Write-CalqueLog 'refuse 403 : calque non active pour cette instance, plus d envoi pendant une heure' }
            else { Write-CalqueLog 'refuse 404 : route absente (Ready Room plus ancienne), plus d envoi pendant une heure' }
        }
        elseif ($code -eq 413) { Write-CalqueLog 'refuse 413 : calque trop gros' }
        elseif ($code -eq 422) { Write-CalqueLog 'refuse 422 : corps illisible ou hors format' }
        elseif ($code -eq 0) { Write-CalqueLog ('echec : aucune reponse (' + $script:CalqueDerniereErreur + '), repartira a la passe suivante') }
        else { Write-CalqueLog ('echec : reponse ' + $code + ', repartira a la passe suivante') }
    }
    catch { Write-CalqueLog ('erreur : ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ', rien n est envoye') }
    finally {
        $script:CalqueMasques = @()
        $script:CalqueReponse = ''
    }
}

