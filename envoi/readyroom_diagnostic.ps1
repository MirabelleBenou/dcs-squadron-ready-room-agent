<#
readyroom_diagnostic.ps1 -- v1.14.0 -- 31 decembre 2026
Le rapport de diagnostic de l'agent : un texte que la Ready Room demande (ordre "diagnostic") ou que l'assistant envoie et garde dans son fichier.
Charge par '.' (dot-source) seulement quand il sert : par le canal d'ordres (readyroom_ordres.ps1) et par l'assistant. Ce fichier ne s'execute pas seul.
Lecture seule : il n'ecrit rien, et n'a pas de code reseau (l'envoi passe par Invoke-OrdresRequete).

Dedans : les versions, les reglages de l'envoi sans le jeton, la tache planifiee, la fin de readyroom_envoi.log et, pour chaque instance ou l'agent est installe,
l'etat et sa cause, les trois versions de l'agent (en service, posee, attendue), etat.txt, erreur.txt, api.txt, le verrou et la date de dcs.log, ses lignes de l'agent, les fichiers de Logs\ReadyRoom (nom, taille, date) et la
version du noyau du dernier .rrlog. De dcs.log, seules les lignes ecrites par l'agent (date, heure, niveau, source READYROOM, [READYROOM) ; les autres
lignes qui contiennent [READYROOM] sont comptees, jamais recopiees.
Jamais : dcs.log entier, le contenu d'un .rrlog (hors la version de sa ligne H), un jeton, un mot de passe, un UCID, une adresse IP, un nom de compte ou de machine.
Un filtre unique (Protect-DiagTexte) passe sur le texte fini ; s'il echoue, aucun texte ne sort d'ici.
Rien n'est lu a travers un lien ou une jonction.

Windows PowerShell 5.1 et PowerShell 7, sans module. ASCII pur (5.1 lit un fichier sans BOM dans la page de code du systeme).
L'appelant fournit Get-ErreurInterne (readyroom_envoi.ps1 ou assistant\noyau.ps1).
#>

# les modules voisins, seulement s'ils ne sont pas deja la (les recharger remettrait leurs variables a zero)
if ($null -eq (Get-Command -Name 'Get-InstancesAvecAgent' -CommandType Function -ErrorAction SilentlyContinue)) { . (Join-Path $PSScriptRoot 'readyroom_maj.ps1') }
if ($null -eq (Get-Command -Name 'Get-EtatInstance' -CommandType Function -ErrorAction SilentlyContinue)) { . (Join-Path $PSScriptRoot 'readyroom_etat.ps1') }
# ce que readyroom_envoi.ps1 definit et que l'assistant n'a pas (le meme texte)
if ($null -eq (Get-Command -Name 'Test-ViolationPartage' -CommandType Function -ErrorAction SilentlyContinue)) {
    function Test-ViolationPartage {
        param($Ex)
        $Ex = Get-ErreurInterne -Ex $Ex
        if ($Ex -isnot [System.IO.IOException]) { return $false }
        $c = $Ex.HResult -band 0xFFFF
        return (($c -eq 32) -or ($c -eq 33) -or ($c -eq 11))
    }
}

# ------------------------------------------------------------------ les constantes
$script:DiagDureeS = 20                   # la fabrication du rapport, en tout : au-dela il part incomplet, et le dit
$script:DiagTailleMax = 262144            # 256 Kio : le rapport envoye
$script:DiagLogTete = 1048576             # dcs.log : le premier Mio
$script:DiagLogQueue = 16777216           # et les 16 derniers
$script:DiagLignesDebut = 20              # les lignes de l'agent gardees : les 20 premieres
$script:DiagLignesFin = 80                # et les 80 dernieres
$script:DiagJournalLignes = 300           # les dernieres lignes de readyroom_envoi.log
$script:DiagJournalOctets = 1048576       # lues dans son dernier Mio
$script:DiagFichiers = 40                 # les fichiers de Logs\ReadyRoom : les plus recents
$script:DiagLigneMax = 4000               # une ligne plus longue n'est pas reprise (la couper pourrait laisser passer un bout de secret)
$script:DiagPieceMax = 1000               # etat.txt, erreur.txt et api.txt : au plus autant de caracteres
$script:DiagNomTache = 'ReadyRoom - envoi'
$script:DiagMasque = '[masque]'
# une ligne de dcs.log ecrite par l'agent, des son debut : date, heure, niveau, la source READYROOM, puis [READYROOM (un pseudo ou un message de joueur ne suffit pas)
$script:DiagLigneAgent = '\A\uFEFF?\d{4}-\d\d-\d\d[ \t]+\d\d:\d\d:\d\d(?:\.\d+)?[ \t]+[A-Z_]+[ \t]+READYROOM(?:[ \t]+\([^)\r\n]*\))?[ \t]*:[ \t]*\[READYROOM'
$script:DiagCeder = $null                 # pose par l'appelant : vrai quand une autre passe demande la main
$script:DiagCede = $false                 # la main a ete demandee pendant ce rapport : il est abandonne
# les comptes de Windows lui-meme : ils ne nomment personne, et les masquer rendrait le rapport illisible
$script:DiagNomsSysteme = @('SYSTEM', 'LOCAL SERVICE', 'NETWORK SERVICE', 'NT AUTHORITY', 'BUILTIN', 'WORKGROUP')

# ------------------------------------------------------------------ le filtre : le seul, sur le texte fini
function Get-DiagNomsMasques {
    param([string[]]$Comptes, [string[]]$Profils)
    # les noms du compte et de la machine a masquer, le plus long en tete
    $bruts = New-Object System.Collections.ArrayList
    foreach ($v in @([System.Environment]::UserName, [System.Environment]::MachineName, [System.Environment]::UserDomainName, $env:USERNAME, $env:COMPUTERNAME, $env:USERDOMAIN)) { $null = $bruts.Add([string]$v) }
    try { $null = $bruts.Add([System.Net.Dns]::GetHostName()) } catch { }
    foreach ($v in @($Comptes)) { $null = $bruts.Add([string]$v) }
    foreach ($v in @($Profils)) {
        if ([string]::IsNullOrEmpty($v)) { continue }
        $s = $v.TrimEnd('\', '/')
        $k = $s.LastIndexOfAny([char[]]@('\', '/'))
        if ($k -ge 0) { $null = $bruts.Add($s.Substring($k + 1)) }
    }
    $res = New-Object System.Collections.ArrayList
    $vus = @{}
    foreach ($v in $bruts) {
        foreach ($part in ([string]$v).Split([char[]]@('\', '@'))) {
            $p = $part.Trim()
            if (($p.Length -eq 0) -or ($p -notmatch '[\p{L}\p{Nd}]') -or ($script:DiagNomsSysteme -contains $p) -or $vus.ContainsKey($p.ToLowerInvariant())) { continue }
            $vus[$p.ToLowerInvariant()] = $true
            $null = $res.Add($p)
        }
    }
    return @($res | Sort-Object -Property @{ Expression = { $_.Length }; Descending = $true })
}

function Get-DiagProfils {
    param([string[]]$Profils)
    # les chemins de profil a masquer : ceux donnes et celui de la session ; jamais une racine de disque
    $bruts = @($Profils) + @([System.Environment]::GetFolderPath([System.Environment+SpecialFolder]::UserProfile), $env:USERPROFILE, $env:HOME)
    $res = New-Object System.Collections.ArrayList
    foreach ($v in $bruts) {
        if ([string]::IsNullOrEmpty($v)) { continue }
        $s = ([string]$v).TrimEnd('\', '/')
        if (($s.Length -le 3) -or ($s.IndexOfAny([char[]]@('\', '/')) -lt 0)) { continue }
        if ($res -notcontains $s) { $null = $res.Add($s) }
    }
    return @($res | Sort-Object -Property @{ Expression = { $_.Length }; Descending = $true })
}

function Get-DiagNomsChemins {
    param([string[]]$Textes)
    # les noms qui suivent \Users\ (ou Utilisateurs, Documents and Settings) dans des chemins ou une ligne de commande
    $res = New-Object System.Collections.ArrayList
    foreach ($t in @($Textes)) {
        if ([string]::IsNullOrEmpty($t)) { continue }
        foreach ($x in [regex]::Matches($t, '[\\/](?:Users|Utilisateurs|Documents and Settings)[\\/]+([^\\/:*?"<>|\r\n\t]+)', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)) {
            $null = $res.Add($x.Groups[1].Value.Trim())
        }
    }
    return @($res)
}

function Test-DiagIPv6 {
    param([string]$Texte)
    $a = $null
    return ([System.Net.IPAddress]::TryParse($Texte.Split('%')[0], [ref]$a) -and ([string]$a.AddressFamily -eq 'InterNetworkV6'))
}

function Protect-DiagTexte {
    param([string]$Texte, [string[]]$Jetons, [string]$Hote, [string[]]$Comptes, [string[]]$Profils)
    # rend le texte masque ; une erreur ici sort de la fonction : rien ne doit partir d'un texte non filtre, quel que soit l'appelant
    $ErrorActionPreference = 'Stop'
    $m = $script:DiagMasque
    $ic = [System.Text.RegularExpressions.RegexOptions]([System.Text.RegularExpressions.RegexOptions]::IgnoreCase -bor [System.Text.RegularExpressions.RegexOptions]::CultureInvariant)
    $t = [regex]::Replace($Texte, '[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]', '')
    # le noyau recopie apres "reponse inattendue" 60 caracteres bruts de la mission (un pseudo, par exemple) : tout le reste de la ligne part
    $t = [regex]::Replace($t, '(reponse inattendue[ \t]*:[ \t]*)[^\r\n]+', ('${1}' + $m), $ic)
    # 1. le jeton, tel quel et derriere "Bearer"
    foreach ($j in @($Jetons)) {
        if (-not [string]::IsNullOrEmpty($j)) { $t = [regex]::Replace($t, [regex]::Escape($j), $m, $ic) }
    }
    $t = [regex]::Replace($t, '(Bearer[ \t]+)[^\s"'']+', ('${1}' + $m), $ic)
    # 2. les mots de passe : identifiants dans une adresse, cles "password = x", "--password x"
    $t = [regex]::Replace($t, '([a-z][a-z0-9+.\-]*://)[^/\\\s"''<>]+@', ('${1}' + $m + '@'), $ic)
    $t = [regex]::Replace($t, '((?:pass(?:word|wd)|pwd|mdp|mot[ _-]?de[ _-]?passe|secret|token|jeton|api[_-]?key|(?<![a-z])pass(?![a-z]))[\w.\-]*\\?["''\]]*[ \t]*(?:=>|[:=])[ \t]*)("(?:[^"\\\r\n]|\\.)*"|''(?:[^''\\\r\n]|\\.)*''|[^\r\n]+)', ('${1}' + $m), $ic)
    $t = [regex]::Replace($t, '((?<![\w-])--?(?:password|passwd|pwd|pass|token|secret|apikey|api-key)[ \t]+)("[^"\r\n]*"|''[^''\r\n]*''|[^\s]+)', ('${1}' + $m), $ic)
    # 3. le chemin du profil
    foreach ($p in @(Get-DiagProfils -Profils $Profils)) {
        foreach ($variante in @($p, $p.Replace('\', '/'), $p.Replace('\', '\\'))) {
            $t = [regex]::Replace($t, ([regex]::Escape($variante) + '(?![\p{L}\p{Nd}_])'), $m, $ic)
        }
    }
    $t = [regex]::Replace($t, '(?<![a-z])[a-z]:(?:\\\\|\\|/)(?:Users|Utilisateurs|Documents and Settings)(?:\\\\|\\|/)[^\\/:*?"<>|\r\n\t]+', $m, $ic)
    # l'adresse https de la Ready Room garde son hote (jamais si c'est une adresse IP)
    $place = [string][char]1 + 'H' + [string][char]2
    if (-not [string]::IsNullOrEmpty($Hote)) { $t = [regex]::Replace($t, ('https://' + [regex]::Escape($Hote) + '(?=[/:?#\s"'']|$)'), $place, $ic) }
    # 4. les adresses IPv6 (validees une a une : une heure n'en est pas une) puis IPv4
    $v6 = [System.Text.RegularExpressions.MatchEvaluator] {
        param($trouve)
        $v = $trouve.Value
        $suite = ''
        while ($v.EndsWith('.') -or ($v.EndsWith(':') -and (-not $v.EndsWith('::')))) {
            $suite = $v.Substring($v.Length - 1) + $suite
            $v = $v.Substring(0, $v.Length - 1)
        }
        # suivie d'un port sans crochets ou precedee d'un groupe colle, l'adresse ne se lit pas en entier : on reessaie sans le dernier groupe, puis sans le premier
        $essais = @($v)
        $k = $v.LastIndexOf(':')
        if ($k -gt 0) { $essais += $v.Substring(0, $k) }
        $k = $v.IndexOf(':')
        if ($k -ge 0) { $essais += $v.Substring($k + 1) }
        foreach ($essai in $essais) { if (Test-DiagIPv6 -Texte $essai) { return ('[masque]' + $suite) } }
        return $trouve.Value
    }
    $t = [regex]::Replace($t, '(?<![0-9A-Za-z_])(?=[0-9A-Fa-f]*:[0-9A-Fa-f.]*:)[0-9A-Fa-f:.]+(?:%[0-9A-Za-z]+)?(?![0-9A-Za-z_])', $v6)
    $t = [regex]::Replace($t, '(?<!\d)(?<!\d\.)(?:(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d?\d)(?!\.?\d)', $m)
    # 5. les suites de 32 chiffres hexadecimaux (UCID, empreintes)
    $t = [regex]::Replace($t, '(?<![0-9A-Fa-f])[0-9A-Fa-f]{32,}(?![0-9A-Fa-f])', $m)
    # 6. les noms du compte et de la machine, en mot entier ; un nom de quatre caracteres au plus, ou "dcs", seulement derriere \Users\ et dans \\nom\
    #    (le chemin du profil est deja masque) : dcs.log, DCS.server et Saved Games\DCS restent lisibles
    $mots = @()
    $courts = @()
    foreach ($n in @(Get-DiagNomsMasques -Comptes $Comptes -Profils $Profils)) {
        if (($n.Length -le 4) -or ($n -eq 'dcs')) { $courts += [regex]::Escape($n) }
        else { $mots += [regex]::Escape($n) }
    }
    if ($mots.Count -gt 0) { $t = [regex]::Replace($t, ('(?<![\p{L}\p{Nd}])(?:' + ($mots -join '|') + ')(?![\p{L}\p{Nd}])'), $m, $ic) }
    if ($courts.Count -gt 0) {
        $choix = '(?:' + ($courts -join '|') + ')'
        $t = [regex]::Replace($t, ('(?<=(?:Users|Utilisateurs|Documents and Settings)(?:\\\\|\\|/))' + $choix + '(?![\p{L}\p{Nd}])'), $m, $ic)
        $t = [regex]::Replace($t, ('(?<![\p{L}\p{Nd}\\:._-])((?:\\\\){1,2})' + $choix + '(?=\\)'), ('${1}' + $m), $ic)
    }
    if (-not [string]::IsNullOrEmpty($Hote)) { $t = $t.Replace($place, 'https://' + $Hote) }
    return $t
}

# ------------------------------------------------------------------ les lectures
function New-DiagBloc {
    param([string]$Titre, [int]$Rang = 0)
    # Rang : 0 jamais coupe ; 1 lignes de journal (coupees d'abord) ; 2 liste de fichiers (coupee en dernier recours)
    return [pscustomobject]@{ Titre = $Titre; Rang = $Rang; Lignes = (New-Object 'System.Collections.Generic.List[string]') }
}

function Add-DiagLigne {
    param($Bloc, [string]$Ligne)
    if ($Ligne.Length -gt $script:DiagLigneMax) { $Ligne = '[line of ' + $Ligne.Length + ' characters left out]' }
    $Bloc.Lignes.Add($Ligne)
}

function Test-DiagCede {
    # une autre passe demande la main : teste entre deux pieces du rapport ; une fois vrai, le reste
    if ((-not $script:DiagCede) -and ($null -ne $script:DiagCeder) -and (& $script:DiagCeder)) { $script:DiagCede = $true }
    return $script:DiagCede
}

function Get-DiagTypeErreur {
    param($Ex)
    return (Get-ErreurInterne -Ex $Ex).GetType().Name
}

function Read-DiagPlage {
    param($Flux, [long]$Depuis, [int]$Longueur)
    # au plus $Longueur octets a partir de $Depuis
    $null = $Flux.Seek($Depuis, [System.IO.SeekOrigin]::Begin)
    $buf = New-Object byte[] $Longueur
    $lu = 0
    while ($lu -lt $Longueur) {
        $n = $Flux.Read($buf, $lu, $Longueur - $lu)
        if ($n -le 0) { break }
        $lu += $n
    }
    return [System.Text.Encoding]::UTF8.GetString($buf, 0, $lu)
}

function Open-DiagFlux {
    param([string]$Chemin)
    # en partageant lecture, ecriture et retrait : DCS et l'envoi continuent d'ecrire
    return (New-Object System.IO.FileStream($Chemin, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete)))
}

function Get-DiagTextePiece {
    param([string]$Chemin)
    # une ligne de etat.txt, de erreur.txt ou de api.txt, telle quelle (les tabulations en " | ") ; 'absent' s'il n'y a pas de fichier
    if (Test-EtatLien -Chemin $Chemin) { return 'link: not read' }
    if (-not [System.IO.File]::Exists($Chemin)) { return 'absent' }
    try {
        $fs = Open-DiagFlux -Chemin $Chemin
        try { $s = Read-DiagPlage -Flux $fs -Depuis 0 -Longueur ([int][Math]::Min([long]4096, $fs.Length)) }
        finally { $fs.Dispose() }
        $s = $s.TrimEnd([char[]]@("`r", "`n")).Replace("`r", '').Replace("`n", ' / ').Replace("`t", ' | ')
        if ($s.Length -gt $script:DiagPieceMax) { return ('[' + $s.Length + ' characters left out]') }
        return $s
    }
    catch { return ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
}

function Add-DiagLignesReadyRoom {
    param($Bloc, [string]$Chemin, $Chrono)
    # les lignes de l'agent dans dcs.log : cherchees dans le premier Mio et les 16 derniers ; les 20 premieres et les 80 dernieres
    if (Test-EtatLien -Chemin $Chemin) { Add-DiagLigne $Bloc 'link: not read'; return }
    if (-not [System.IO.File]::Exists($Chemin)) { Add-DiagLigne $Bloc 'no dcs.log'; return }
    $morceaux = @()
    $fs = Open-DiagFlux -Chemin $Chemin
    try {
        $long = $fs.Length
        if ($long -le ($script:DiagLogTete + $script:DiagLogQueue)) { $morceaux = @(Read-DiagPlage -Flux $fs -Depuis 0 -Longueur ([int]$long)) }
        else {
            # les lignes coupees aux bords des deux plages sont ecartees : un bout de secret ne doit pas echapper au filtre
            $tete = Read-DiagPlage -Flux $fs -Depuis 0 -Longueur $script:DiagLogTete
            $k = $tete.LastIndexOf([char]10)
            $tete = $tete.Substring(0, [Math]::Max(0, $k))
            $queue = Read-DiagPlage -Flux $fs -Depuis ($long - $script:DiagLogQueue) -Longueur $script:DiagLogQueue
            $k = $queue.IndexOf([char]10)
            if ($k -lt 0) { $queue = '' } else { $queue = $queue.Substring($k + 1) }
            $morceaux = @($tete, $queue)
        }
    }
    finally { $fs.Dispose() }
    $agent = New-Object System.Text.RegularExpressions.Regex($script:DiagLigneAgent)
    $marque = '[READYROOM'
    $ordinal = [System.StringComparison]::Ordinal
    # 1. les dernieres lignes de l'agent, cherchees depuis la fin : la borne de temps ne rend jamais de vieilles lignes a la place des plus recentes
    $dernieres = New-Object 'System.Collections.Generic.List[string]'
    $bornePiece = -1          # ou commence la plus ancienne des dernieres lignes : les premieres se cherchent avant elle
    $borneDebut = 0
    $tours = 0
    $stop = $false
    for ($p = $morceaux.Count - 1; ($p -ge 0) -and (-not $stop) -and ($dernieres.Count -lt $script:DiagLignesFin); $p--) {
        $texte = $morceaux[$p]
        $i = $texte.Length - 1
        while (($i -ge 0) -and ($dernieres.Count -lt $script:DiagLignesFin)) {
            $i = $texte.LastIndexOf($marque, $i, $ordinal)
            if ($i -lt 0) { break }
            $debut = $texte.LastIndexOf([char]10, $i) + 1
            $fin = $texte.IndexOf([char]10, $i)
            if ($fin -lt 0) { $fin = $texte.Length }
            $ligne = $texte.Substring($debut, $fin - $debut).TrimEnd("`r")
            if ($agent.IsMatch($ligne)) {
                $dernieres.Add($ligne)
                $bornePiece = $p
                $borneDebut = $debut
            }
            $i = $debut - 1
            $tours++
            if ((($tours % 500) -eq 0) -and (Test-DiagCede)) { return }
            if (($dernieres.Count -gt 0) -and ($Chrono.Elapsed.TotalSeconds -ge $script:DiagDureeS)) { $stop = $true; break }
        }
    }
    $dernieres.Reverse()
    # 2. depuis le debut : les premieres lignes (sans doublon avec les dernieres), et le compte des lignes non recopiees
    $premieres = New-Object 'System.Collections.Generic.List[string]'
    $nbAgent = 0
    $autres = 0
    $stop = $false
    for ($p = 0; ($p -lt $morceaux.Count) -and (-not $stop); $p++) {
        $texte = $morceaux[$p]
        $i = 0
        while ($i -lt $texte.Length) {
            if ($Chrono.Elapsed.TotalSeconds -ge $script:DiagDureeS) { $stop = $true; break }
            $i = $texte.IndexOf($marque, $i, $ordinal)
            if ($i -lt 0) { break }
            $debut = $texte.LastIndexOf([char]10, $i) + 1
            $fin = $texte.IndexOf([char]10, $i)
            if ($fin -lt 0) { $fin = $texte.Length }
            $ligne = $texte.Substring($debut, $fin - $debut).TrimEnd("`r")
            if ($agent.IsMatch($ligne)) {
                $nbAgent++
                if (($premieres.Count -lt $script:DiagLignesDebut) -and (($p -lt $bornePiece) -or (($p -eq $bornePiece) -and ($debut -lt $borneDebut)))) { $premieres.Add($ligne) }
            }
            elseif ($ligne.IndexOf('[READYROOM]', $ordinal) -ge 0) { $autres++ }
            $i = $fin + 1
            $tours++
            if ((($tours % 500) -eq 0) -and (Test-DiagCede)) { return }
        }
    }
    foreach ($l in $premieres) { Add-DiagLigne $Bloc $l }
    if ($stop) { Add-DiagLigne $Bloc '[search stopped at the time limit: lines may be missing before the last ones]' }
    else {
        $sautees = $nbAgent - $premieres.Count - $dernieres.Count
        if ($sautees -gt 0) { Add-DiagLigne $Bloc ('[' + $sautees + ' lines skipped]') }
    }
    foreach ($l in $dernieres) { Add-DiagLigne $Bloc $l }
    if (($premieres.Count + $dernieres.Count) -eq 0) { Add-DiagLigne $Bloc 'none' }
    if ($autres -gt 0) { Add-DiagLigne $Bloc ('[' + $autres + ' lines of another form left out]') }
}

function Add-DiagJournal {
    param($Bloc, [string]$Chemin)
    # les 300 dernieres lignes de readyroom_envoi.log (lues dans son dernier Mio)
    if (Test-EtatLien -Chemin $Chemin) { Add-DiagLigne $Bloc 'link: not read'; return }
    if (-not [System.IO.File]::Exists($Chemin)) { Add-DiagLigne $Bloc 'no log file'; return }
    $fs = Open-DiagFlux -Chemin $Chemin
    try {
        $n = [int][Math]::Min([long]$script:DiagJournalOctets, $fs.Length)
        $coupe = ($fs.Length -gt $n)
        $texte = Read-DiagPlage -Flux $fs -Depuis ($fs.Length - $n) -Longueur $n
    }
    finally { $fs.Dispose() }
    $lignes = @($texte.Split([char]10) | ForEach-Object { $_.TrimEnd("`r") } | Where-Object { $_.Length -gt 0 })
    if ($coupe -and ($lignes.Count -gt 0)) { $lignes = @($lignes | Select-Object -Skip 1) }
    if ($lignes.Count -gt $script:DiagJournalLignes) { $lignes = @($lignes[($lignes.Count - $script:DiagJournalLignes)..($lignes.Count - 1)]) }
    foreach ($l in $lignes) { Add-DiagLigne $Bloc $l }
    if ($lignes.Count -eq 0) { Add-DiagLigne $Bloc 'empty' }
}

function Read-DiagReglages {
    param([string]$Chemin)
    # { Objet (le JSON, ou $null) ; Etat ('' ou pourquoi on ne l'a pas) }
    if ([string]::IsNullOrEmpty($Chemin) -or (-not [System.IO.File]::Exists($Chemin))) { return [pscustomobject]@{ Objet = $null; Etat = 'no settings file' } }
    if (Test-EtatLien -Chemin $Chemin) { return [pscustomobject]@{ Objet = $null; Etat = 'link: not read' } }
    try {
        $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($Chemin, (New-Object System.Text.UTF8Encoding($false))))
        if (($null -eq $o) -or ($o -isnot [System.Management.Automation.PSCustomObject])) { return [pscustomobject]@{ Objet = $null; Etat = 'unreadable: not a JSON object' } }
        return [pscustomobject]@{ Objet = $o; Etat = '' }
    }
    catch { return [pscustomobject]@{ Objet = $null; Etat = ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) } }
}

function Get-DiagValeur {
    param($Objet, [string]$Cle)
    # la valeur texte d'une cle des reglages, ou ''
    if ($null -eq $Objet) { return '' }
    $p = $Objet.PSObject.Properties[$Cle]
    if (($null -eq $p) -or ($p.Value -isnot [string])) { return '' }
    return ([string]$p.Value).Trim()
}

function Get-DiagTache {
    # la tache planifiee, lue comme l'assistant la lit
    $o = [pscustomobject]@{ Lisible = $true; Existe = $false; Etat = ''; Compte = ''; Connexion = ''; Execute = ''; Arguments = ''; DernierResultat = $null; DernierLancementUtc = $null; ProchainLancementUtc = $null }
    $err = $null
    $t = Get-ScheduledTask -TaskName $script:DiagNomTache -ErrorAction SilentlyContinue -ErrorVariable err
    if ($null -eq $t) {
        foreach ($e in @($err)) { if (($null -ne $e) -and ($e.CategoryInfo.Category -ne 'ObjectNotFound')) { $o.Lisible = $false } }
        return $o
    }
    $o.Existe = $true
    $o.Etat = [string]$t.State
    $o.Compte = [string]$t.Principal.UserId
    $o.Connexion = [string]$t.Principal.LogonType
    $actions = @($t.Actions)
    if ($actions.Count -gt 0) { $o.Execute = [string]$actions[0].Execute; $o.Arguments = [string]$actions[0].Arguments }
    try {
        $i = Get-ScheduledTaskInfo -TaskName $script:DiagNomTache -ErrorAction Stop
        $o.DernierResultat = [int64]$i.LastTaskResult
        if ($i.LastRunTime.Year -ge 2000) { $o.DernierLancementUtc = $i.LastRunTime.ToUniversalTime() }
        if ($i.NextRunTime.Year -ge 2000) { $o.ProchainLancementUtc = $i.NextRunTime.ToUniversalTime() }
    }
    catch { }
    return $o
}

# ------------------------------------------------------------------ les sections
function Add-DiagVersions {
    param($Bloc, [string]$Paquet)
    $version = 'absent'
    try {
        $f = [System.IO.Path]::Combine($Paquet, 'maj.json')
        if ([System.IO.File]::Exists($f)) { $version = [string](ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($f))).version }
    }
    catch { $version = 'unreadable: ' + (Get-DiagTypeErreur $_.Exception) }
    Add-DiagLigne $Bloc ('package: ' + $version)
    $envoi = 'absent'
    try {
        $f = [System.IO.Path]::Combine($Paquet, 'envoi', 'readyroom_envoi.ps1')
        if ([System.IO.File]::Exists($f)) {
            $m = [regex]::Match([System.IO.File]::ReadAllText($f), 'readyroom_envoi\.ps1 -- (v[0-9][0-9.]*)')
            if ($m.Success) { $envoi = $m.Groups[1].Value } else { $envoi = 'unknown' }
        }
    }
    catch { $envoi = 'unreadable: ' + (Get-DiagTypeErreur $_.Exception) }
    Add-DiagLigne $Bloc ('upload script: ' + $envoi)
    Add-DiagLigne $Bloc ('Windows: ' + [System.Environment]::OSVersion.VersionString)
    $ed = ''
    if ($PSVersionTable.ContainsKey('PSEdition')) { $ed = ' (' + $PSVersionTable['PSEdition'] + ')' }
    Add-DiagLigne $Bloc ('PowerShell: ' + $PSVersionTable.PSVersion.ToString() + $ed)
}

function Add-DiagReglages {
    param($Bloc, $Reglages, [string]$Chemin)
    # les cles connues, sans le jeton ; des autres, le nom seul
    Add-DiagLigne $Bloc ('file: ' + $Chemin)
    if ($null -eq $Reglages.Objet) { Add-DiagLigne $Bloc $Reglages.Etat; return }
    $jeton = 'no'
    if ((Get-DiagValeur $Reglages.Objet 'jeton').Length -gt 0) { $jeton = 'yes' }
    Add-DiagLigne $Bloc ('token set: ' + $jeton)
    $connues = @('adresse', 'dossier', 'saved_games', 'purge_jours', 'stable_min', 'borne_extinction_s', 'maj_mode', 'maj_pilotage', 'ordres', 'etat', 'pilotage_serveur', 'arret_machine', 'bg_actif', 'bg_dossier', 'bg_coalition', 'bg_psql')
    foreach ($cle in $connues) {
        $p = $Reglages.Objet.PSObject.Properties[$cle]
        $v = '(not set)'
        if ($null -ne $p) {
            if ($p.Value -is [string]) { $v = $p.Value }
            else { $v = ConvertTo-Json -InputObject $p.Value -Compress -WarningAction SilentlyContinue }
        }
        Add-DiagLigne $Bloc ($cle + ': ' + $v)
    }
    $autres = @($Reglages.Objet.PSObject.Properties | Where-Object { ($connues -notcontains $_.Name) -and ($_.Name -ne 'jeton') } | ForEach-Object { $_.Name })
    if ($autres.Count -gt 0) { Add-DiagLigne $Bloc ('other keys (values not reported): ' + ($autres -join ', ')) }
}

function Add-DiagTache {
    param($Bloc, $Tache)
    Add-DiagLigne $Bloc ('name: ' + $script:DiagNomTache)
    if ($null -eq $Tache) { $Tache = Get-DiagTache }
    if (-not $Tache.Lisible) { Add-DiagLigne $Bloc 'unreadable: access denied or no scheduler'; return }
    if (-not $Tache.Existe) { Add-DiagLigne $Bloc 'not registered'; return }
    Add-DiagLigne $Bloc ('state: ' + $Tache.Etat)
    $meme = 'no'
    $compte = ([string]$Tache.Compte).Split('\')[-1]
    if ([string]::Equals($compte, [System.Environment]::UserName, [System.StringComparison]::OrdinalIgnoreCase)) { $meme = 'yes' }
    Add-DiagLigne $Bloc ('runs as the account that built this report: ' + $meme)
    Add-DiagLigne $Bloc ('logon type: ' + $Tache.Connexion)
    Add-DiagLigne $Bloc ('command: ' + $Tache.Execute + ' ' + $Tache.Arguments)
    foreach ($paire in @(@('last result', $Tache.DernierResultat), @('last run (UTC)', $Tache.DernierLancementUtc), @('next run (UTC)', $Tache.ProchainLancementUtc))) {
        $v = '-'
        if ($null -ne $paire[1]) {
            $v = [string]$paire[1]
            if ($paire[1] -is [DateTime]) { $v = Format-EtatDate -Date $paire[1] }
        }
        Add-DiagLigne $Bloc ($paire[0] + ': ' + $v)
    }
}

function Test-DiagLienSous {
    param([string]$Racine, [string[]]$Segments)
    # vrai si la racine ou un des segments sous elle est un lien ou une jonction
    $p = $Racine
    if (Test-EtatLien -Chemin $p) { return $true }
    foreach ($s in $Segments) {
        $p = [System.IO.Path]::Combine($p, $s)
        if (Test-EtatLien -Chemin $p) { return $true }
    }
    return $false
}

function Add-DiagInstance {
    param($Blocs, $Instance, $Chrono)
    $c = $Instance.Chemin
    $logs = [System.IO.Path]::Combine($c, 'Logs')
    $log = [System.IO.Path]::Combine($logs, 'dcs.log')
    $rr = [System.IO.Path]::Combine($logs, 'ReadyRoom')
    $dossierEtat = [System.IO.Path]::Combine($rr, 'etat')

    $b = New-DiagBloc ('## Instance ' + $Instance.Nom)
    $Blocs.Add($b)
    try {
        $lienLog = Test-DiagLienSous -Racine $c -Segments @('Logs', 'dcs.log')
        $ligne = $null
        if (-not (Test-EtatChemin -Instance $c)) { $ligne = Read-EtatFichier -Chemin ([System.IO.Path]::Combine($dossierEtat, 'etat.txt')) }
        $verrou = 'illisible'
        $dernier = $null
        $taille = $null
        if (-not $lienLog) {
            $verrou = Get-EtatVerrou -Chemin $log
            if ($verrou -cne 'absent') {
                $fi = New-Object System.IO.FileInfo($log)
                if ($fi.Exists) { $dernier = $fi.LastWriteTimeUtc; $taille = $fi.Length }
            }
        }
        $e = Get-EtatInstance -Ligne $ligne -Verrou $verrou -DernierLog $dernier -Maintenant ([DateTime]::UtcNow)
        Add-DiagLigne $b ('state: ' + $e.Etat)
        if ($e.Etat -ceq 'inconnu') { Add-DiagLigne $b ('cause: ' + (Get-EtatCause -Instance $c -Verrou $verrou -Ligne $ligne -Maintenant ([DateTime]::UtcNow))) }
        if ($null -ne $e.Depuis) { Add-DiagLigne $b ('since: ' + $e.Depuis) }
        if ($null -ne $e.Mission) { Add-DiagLigne $b ('mission: ' + [regex]::Match([string]$e.Mission, '[^/\\]*\z').Value) }
        if ($null -ne $e.Joueurs) { Add-DiagLigne $b ('players: ' + $e.Joueurs) }
        $versions = Get-EtatVersions -Instance $c -Etat $e.Etat -Verrou $verrou -Maintenant ([DateTime]::UtcNow)
        foreach ($k in @(@('agent_service', $versions.Service), @('agent_pose', $versions.Pose), @('agent_attend', $versions.Attend))) {
            $val = 'null'
            if ($null -ne $k[1]) { $val = [string]$k[1] }
            Add-DiagLigne $b ($k[0] + ': ' + $val)
        }
        $mots = @{ 'tenu' = 'held by DCS'; 'libre' = 'free'; 'absent' = 'absent'; 'illisible' = 'unreadable' }
        $v = $mots[$verrou]
        if ($lienLog) { $v = 'link: not read' }
        if ($null -ne $dernier) { $v += ', last write ' + (Format-EtatDate -Date $dernier) + ', ' + $taille + ' bytes' }
        Add-DiagLigne $b ('dcs.log: ' + $v)
    }
    catch { Add-DiagLigne $b ('state unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
    if (Test-DiagCede) { return }
    try {
        if ((Test-DiagLienSous -Racine $c -Segments @('Scripts', 'Hooks', 'readyroom_agent.lua')) -or (Test-DiagLienSous -Racine $c -Segments @('Scripts', 'ReadyRoom', 'readyroom_agent_noyau.lua')) -or
            (Test-DiagLienSous -Racine $c -Segments @('Scripts', 'ReadyRoom', 'readyroom_agent_reglages.lua'))) { Add-DiagLigne $b 'agent files: link, not read' }
        else {
            $a = Get-AgentInstance -Instance $Instance
            Add-DiagLigne $b ('agent: core ' + $a.Version + ', loader ' + $a.Chargeur + ', mode ' + $a.Mode)
        }
    }
    catch { Add-DiagLigne $b ('agent files unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
    if (Test-DiagCede) { return }
    try {
        if (Test-EtatChemin -Instance $c) {
            Add-DiagLigne $b 'etat folder: a link or junction on its path, not read'
        }
        else {
            if ([System.IO.Directory]::Exists($dossierEtat)) { Add-DiagLigne $b 'etat folder: present' } else { Add-DiagLigne $b 'etat folder: absent' }
            Add-DiagLigne $b ('etat.txt: ' + (Get-DiagTextePiece ([System.IO.Path]::Combine($dossierEtat, 'etat.txt'))))
            Add-DiagLigne $b ('erreur.txt: ' + (Get-DiagTextePiece ([System.IO.Path]::Combine($dossierEtat, 'erreur.txt'))))
            Add-DiagLigne $b ('api.txt: ' + (Get-DiagTextePiece ([System.IO.Path]::Combine($dossierEtat, 'api.txt'))))
        }
        $noyau = Get-EtatNoyau -Instance $c
        if ($noyau.Length -eq 0) { $noyau = 'none' }
        Add-DiagLigne $b ('core version of the last recording: ' + $noyau)
    }
    catch { Add-DiagLigne $b ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
    if (Test-DiagCede) { return }

    $f = New-DiagBloc ('### Files in Logs\ReadyRoom of ' + $Instance.Nom + ' (' + $script:DiagFichiers + ' most recent)') 2
    $Blocs.Add($f)
    try {
        if (Test-DiagLienSous -Racine $c -Segments @('Logs', 'ReadyRoom')) { Add-DiagLigne $f 'link: not read' }
        elseif (-not [System.IO.Directory]::Exists($rr)) { Add-DiagLigne $f 'no folder' }
        else {
            $tous = @((New-Object System.IO.DirectoryInfo($rr)).GetFiles() | Where-Object { ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -eq 0 } |
                    Sort-Object -Property LastWriteTimeUtc, Name)
            if ($tous.Count -gt $script:DiagFichiers) {
                Add-DiagLigne $f ('[' + ($tous.Count - $script:DiagFichiers) + ' older files not listed]')
                $tous = @($tous[($tous.Count - $script:DiagFichiers)..($tous.Count - 1)])
            }
            foreach ($x in $tous) { Add-DiagLigne $f ((Format-EtatDate -Date $x.LastWriteTimeUtc) + '  ' + $x.Length + '  ' + $x.Name) }
            if ($tous.Count -eq 0) { Add-DiagLigne $f 'empty' }
        }
    }
    catch { Add-DiagLigne $f ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
    if (Test-DiagCede) { return }

    $j = New-DiagBloc ('### [READYROOM] lines of dcs.log of ' + $Instance.Nom) 1
    $Blocs.Add($j)
    try {
        if (Test-DiagLienSous -Racine $c -Segments @('Logs')) { Add-DiagLigne $j 'link: not read' }
        else { Add-DiagLignesReadyRoom -Bloc $j -Chemin $log -Chrono $Chrono }
    }
    catch { Add-DiagLigne $j ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
}

# ------------------------------------------------------------------ la taille : les plus vieilles lignes de journal s'en vont, jamais une section
function Get-DiagOctets {
    param([string]$Texte)
    return [System.Text.Encoding]::UTF8.GetByteCount($Texte)
}

function Remove-DiagLignes {
    param($Blocs, [long]$Octets)
    # retire au moins $Octets octets : la plus vieille ligne du plus gros bloc de journal, puis des listes de fichiers ; rend le nombre de lignes retirees
    $tailles = New-Object long[] $Blocs.Count
    for ($i = 0; $i -lt $Blocs.Count; $i++) {
        if ($Blocs[$i].Rang -gt 0) { foreach ($l in $Blocs[$i].Lignes) { $tailles[$i] += (Get-DiagOctets $l) + 2 } }
    }
    $retire = [long]0
    $n = 0
    while ($retire -lt $Octets) {
        $choisi = -1
        foreach ($rang in 1, 2) {
            for ($i = 0; $i -lt $Blocs.Count; $i++) {
                if (($Blocs[$i].Rang -eq $rang) -and ($Blocs[$i].Lignes.Count -gt 0) -and (($choisi -lt 0) -or ($tailles[$i] -gt $tailles[$choisi]))) { $choisi = $i }
            }
            if ($choisi -ge 0) { break }
        }
        if ($choisi -lt 0) { break }
        $taille = (Get-DiagOctets $Blocs[$choisi].Lignes[0]) + 2
        $Blocs[$choisi].Lignes.RemoveAt(0)
        $tailles[$choisi] -= $taille
        $retire += $taille
        $n++
    }
    return $n
}

function ConvertTo-DiagTexte {
    param($Blocs, [int]$Coupees)
    $sb = New-Object System.Text.StringBuilder
    $premier = $true
    foreach ($b in $Blocs) {
        if (-not $premier) { $null = $sb.Append("`r`n") }
        $null = $sb.Append($b.Titre).Append("`r`n")
        foreach ($l in $b.Lignes) { $null = $sb.Append($l).Append("`r`n") }
        if ($premier -and ($Coupees -gt 0)) { $null = $sb.Append('cut to fit 256 KiB: ' + $Coupees + ' oldest log lines removed').Append("`r`n") }
        $premier = $false
    }
    return $sb.ToString()
}

# ------------------------------------------------------------------ le rapport
function Get-DiagRapport {
    param(
        [string]$Paquet,          # le dossier du paquet (maj.json, envoi\)
        [string]$Config,          # la configuration de l'envoi
        [string]$Journal,         # readyroom_envoi.log
        [string]$Origine,         # 'order' ou 'assistant'
        $Tache = $null,           # la tache deja lue (l'assistant) ; $null : elle est lue ici
        [string]$RacineDefaut = '',
        [string[]]$Comptes = @(), # des comptes a masquer en plus
        [string[]]$Profils = @(), # des profils a masquer en plus
        [string[]]$Jetons = @(),  # des jetons a masquer en plus
        [scriptblock]$Ceder = $null   # vrai quand une autre passe demande la main (le canal d'ordres)
    )
    # rend le rapport, filtre et dans la borne de taille ; $null s'il est abandonne pour ceder la main ; une erreur du filtre ou un rapport qu'on ne peut
    # reduire sort d'ici (rien ne part)
    $script:DiagCeder = $Ceder
    $script:DiagCede = $false
    $chrono = [System.Diagnostics.Stopwatch]::StartNew()
    $blocs = New-Object System.Collections.ArrayList
    $tete = New-DiagBloc '## Ready Room agent diagnostic'
    $null = $blocs.Add($tete)
    Add-DiagLigne $tete ('generated (UTC): ' + (Format-EtatDate -Date ([DateTime]::UtcNow)))
    Add-DiagLigne $tete ('requested by: ' + $Origine)

    $b = New-DiagBloc '## Versions'
    $null = $blocs.Add($b)
    try { Add-DiagVersions -Bloc $b -Paquet $Paquet }
    catch { Add-DiagLigne $b ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
    if (Test-DiagCede) { return $null }

    $reglages = Read-DiagReglages -Chemin $Config
    $jetonsLus = @($Jetons) + @(Get-DiagValeur $reglages.Objet 'jeton')
    $hote = ''
    $u = $null
    if ([System.Uri]::TryCreate((Get-DiagValeur $reglages.Objet 'adresse'), [System.UriKind]::Absolute, [ref]$u)) {
        if (($u.Scheme -eq 'https') -and ($u.HostNameType -eq [System.UriHostNameType]::Dns)) { $hote = $u.Host }
    }

    $b = New-DiagBloc '## Agent settings (readyroom_envoi.json)'
    $null = $blocs.Add($b)
    try { Add-DiagReglages -Bloc $b -Reglages $reglages -Chemin $Config }
    catch { Add-DiagLigne $b ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
    if (Test-DiagCede) { return $null }

    $b = New-DiagBloc '## Scheduled task'
    $null = $blocs.Add($b)
    $comptesLus = @($Comptes) + @(Get-DiagNomsChemins -Textes @((Get-DiagValeur $reglages.Objet 'dossier'), (Get-DiagValeur $reglages.Objet 'saved_games'), $Config, $Journal))
    try {
        if ($null -eq $Tache) { $Tache = Get-DiagTache }
        if ($Tache.Existe) {
            $comptesLus += [string]$Tache.Compte
            $comptesLus += @(Get-DiagNomsChemins -Textes @(([string]$Tache.Execute + ' ' + [string]$Tache.Arguments)))
        }
        Add-DiagTache -Bloc $b -Tache $Tache
    }
    catch { Add-DiagLigne $b ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
    if (Test-DiagCede) { return $null }

    $b = New-DiagBloc ('## Upload log (readyroom_envoi.log, last ' + $script:DiagJournalLignes + ' lines)') 1
    $null = $blocs.Add($b)
    try { Add-DiagJournal -Bloc $b -Chemin $Journal }
    catch { Add-DiagLigne $b ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
    if (Test-DiagCede) { return $null }

    # les instances ou l'agent est installe (32 au plus)
    $incomplet = $false
    $b = New-DiagBloc '## Instances with the agent'
    $null = $blocs.Add($b)
    try {
        $dossier = Get-DiagValeur $reglages.Objet 'dossier'
        $racine = Get-DiagValeur $reglages.Objet 'saved_games'
        if (($racine.Length -eq 0) -and ($dossier.Length -gt 0)) {
            $m = [regex]::Match($dossier.TrimEnd('\', '/'), '^(?<racine>.+)[\\/][^\\/]+[\\/]Logs[\\/]ReadyRoom$', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
            if ($m.Success) { $racine = $m.Groups['racine'].Value }
        }
        if (($racine.Length -eq 0) -and ($dossier.Length -eq 0)) { $racine = $RacineDefaut }
        Add-DiagLigne $b ('Saved Games folder: ' + $racine)
        $instances = @(Get-InstancesAvecAgent -Racine $racine -DossierEnregistrements $dossier)
        Add-DiagLigne $b ('found: ' + $instances.Count)
        $listes = New-Object 'System.Collections.Generic.List[object]'
        foreach ($i in $instances) {
            if (Test-DiagCede) { break }
            if ($chrono.Elapsed.TotalSeconds -ge $script:DiagDureeS) { $incomplet = $true; break }
            Add-DiagInstance -Blocs $listes -Instance $i -Chrono $chrono
        }
        $blocs.AddRange($listes.ToArray())
    }
    catch { Add-DiagLigne $b ('unreadable: ' + (Get-DiagTypeErreur $_.Exception)) }
    if ($incomplet -or ($chrono.Elapsed.TotalSeconds -ge $script:DiagDureeS)) { Add-DiagLigne $tete ('incomplete: the ' + $script:DiagDureeS + ' s limit was reached') }

    # d'abord un degrossissage (le filtre n'a pas a lire des megaoctets), puis le filtre sur le texte fini, et la borne sur ce qu'il rend
    $coupees = 0
    $texte = ConvertTo-DiagTexte -Blocs $blocs -Coupees 0
    $exces = [long](Get-DiagOctets $texte) - 2 * $script:DiagTailleMax
    if ($exces -gt 0) { $coupees += Remove-DiagLignes -Blocs $blocs -Octets $exces }
    while ($true) {
        if (Test-DiagCede) { return $null }
        $texte = Protect-DiagTexte -Texte (ConvertTo-DiagTexte -Blocs $blocs -Coupees $coupees) -Jetons $jetonsLus -Hote $hote -Comptes $comptesLus -Profils $Profils
        $exces = [long](Get-DiagOctets $texte) - $script:DiagTailleMax
        if ($exces -le 0) { return $texte }
        $n = Remove-DiagLignes -Blocs $blocs -Octets ($exces + 256)
        if ($n -eq 0) { throw 'rapport trop gros' }
        $coupees += $n
    }
}
