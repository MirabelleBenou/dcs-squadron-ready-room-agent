<#
readyroom_pilotage.ps1 -- v1.14.0 -- 31 decembre 2026
Le pilotage des missions : la Ready Room demande de charger, relancer, mettre en pause, reprendre ou arreter une mission ; l'agent depose l'ordre pour le hook,
qui agit dans DCS, et rend ce que le hook en dit. Il est charge par '.' (dot-source) par readyroom_envoi.ps1, seulement au passage periodique, quand la case
" Piloter le serveur depuis la Ready Room " est cochee (cle pilotage_serveur), ou pour retirer le dossier d'une case qui ne l'est plus. Ce fichier ne
s'execute pas seul.

Le dossier <instance>\Logs\ReadyRoom\commande\ relie l'agent au hook (jamais a travers un lien ou une jonction). Une ligne par fichier, champs separes par des
tabulations, " fin " au bout ; ecriture en deux temps. L'agent ecrit ordre.txt, annule.txt, suivi.txt (ce qu'il a depose et ce qu'il reste a rendre) et ferme.txt
(case decochee : le hook ne joue plus rien) ; le hook ecrit pris.txt, resultat.txt, missions.txt et vie.txt. Un ordre ne se retire que par renommage : la prise
par le hook est le meme geste, un seul des deux gagne.
La case est relue a chaque tour du suivi : decochee en plein passage, elle prend effet aussitot.

Depuis la 1.13.0, les ordres mission-deposer et mission-supprimer sont traites par readyroom_depot.ps1, charge avec ce module ; le hook ecrit aussi
chemins.txt (les chemins de la liste de DCS, jamais envoyes).

Depuis la 1.12.0, l'ordre pause-auto ecrit regle.txt, la regle de la pause automatique que le hook lit : ni ordre.txt ni suivi du hook, DCS arrete ne
l'empeche pas. La case lue decochee l'efface ; recochee, la regle repart de dcs. Une configuration illisible arrete le pilotage sans effacer la regle.

Ce qui part : les resultats des ordres, et la liste des missions de chaque instance (POST, l'adresse dont le dernier segment rrlog devient missions) : des
identifiants et des noms de fichiers sans chemin. Ni chemin, ni nom de mission, ni jeton au journal.

Windows PowerShell 5.1 et PowerShell 7, sans module. ASCII pur (5.1 lit un fichier sans BOM dans la page de code du systeme).
L'appelant fournit, pour le journal, $script:PilJournal (un bloc qui recoit une ligne de texte), et les fonctions de readyroom_envoi.ps1 (Get-ErreurInterne,
Get-RacineSavedGames, Get-ConfigurationEnvoi) et de readyroom_maj.ps1 (Get-InstancesAvecAgent, Test-EtatLien, Remove-CommandeDossier).
#>

# l'etat du serveur sert a savoir si DCS tourne (et charge le canal, pour la requete) ; il n'est charge que s'il ne l'est pas
if ($null -eq (Get-Command -Name 'Get-EtatInstance' -CommandType Function -ErrorAction SilentlyContinue)) { . (Join-Path $PSScriptRoot 'readyroom_etat.ps1') }
. (Join-Path $PSScriptRoot 'readyroom_depot.ps1')          # le depot et la suppression de missions (1.13.0)

# ------------------------------------------------------------------ les constantes
$script:PilPriseS = 15                    # pas pris en 15 s : l'ordre est retire
$script:PilTenuS = 120                    # tenu depuis plus de 2 min : " trop tard : redemander "
$script:PilChargementS = 300              # pas de demarrage de mission en 5 min : " chargement trop long "
$script:PilVieS = 30                      # le hook a donne signe de vie depuis 30 s au plus
$script:PilEssaiS = 900                   # un resultat sans reponse se retente 15 min au plus
$script:PilDelaiPostS = 5                 # le delai d'un POST a cote d'un GET (3 quand le signal de cession est la)
$script:PilDelaiCedeS = 3
$script:PilListeRepriseS = 20             # une liste sans reponse ne repart pas avant 20 s
$script:PilFermeS = 900                   # case decochee : le dossier attend ce qui reste a rendre, 15 min au plus
$script:PilLectureMax = 262144
$script:PilCorpsMax = 65536               # 64 Kio : la liste envoyee
$script:PilTexteMax = 200
$script:PilNoyau = New-Object System.Version(1, 11, 0)          # le premier noyau qui sait piloter
$script:PilNoyauPause = New-Object System.Version(1, 12, 0)     # le premier noyau qui sait la pause automatique
$script:PilRegles = @('dcs', 'jamais', 'sans-joueur', 'chargement')          # les regles de la pause automatique
$script:PilChamps = 21                    # les champs de pris.txt

$script:PilJournal = $null
$script:PilCfg = $null
$script:PilPaquet = ''
$script:PilConfig = ''                    # le fichier de configuration, relu a chaque tour du suivi
$script:PilFermee = $false                # la case est decochee (ou la configuration illisible) : plus rien ne se depose jusqu'a la fin du passage
$script:PilDecochee = $false              # la configuration a ete lue et la case y est decochee : la regle de la pause automatique s'efface
$script:PilArretEnCours = $false          # un arret de la machine court (readyroom_arret.ps1) : aucun depot ne tourne
$script:PilPostes = 0                     # les POST de ce tour du suivi (au signal de cession, le suivant attend le prochain passage)
$script:PilInstances = @()
$script:PilEssayes = @{}                  # les resultats postes sans reponse dans ce passage
$script:PilAbsents = @{}                  # les ordres dont aucun fichier ne parle, vus une fois
$script:PilListes = @{}                   # par instance : le texte de missions.txt recu par la Ready Room (ou refuse)
$script:PilListesEssai = @{}
$script:PilListeArret = $false
$script:PilDit = @{}
$script:PilUtf8 = New-Object System.Text.UTF8Encoding($false)

function Write-PilLog {
    param([string]$Texte)
    if ($null -ne $script:PilJournal) { & $script:PilJournal $Texte }
}

function Write-PilErreur {
    param($Ex)
    $t = (Get-ErreurInterne -Ex $Ex).GetType().Name
    if ($script:PilDit.ContainsKey($t)) { return }
    $script:PilDit[$t] = $true
    Write-PilLog ('erreur : ' + $t)
}

function Get-PilTexte {
    param([string]$Cle)
    # les details rendus a la Ready Room (le fichier est en ASCII)
    $e = [string][char]0xE9
    $a = [string][char]0xE0
    $ec = [string][char]0xEA
    $eg = [string][char]0xE8
    switch ($Cle) {
        'refuse-serveur' { return ('refus' + $e + ' sur le serveur') }
        'tard' { return 'trop tard : redemander' }
        'pret' { return ('pas pr' + $ec + 't : attend la prochaine mission') }
        'arrete' { return ('DCS arr' + $ec + 't' + $e) }
        'sest-arrete' { return ('DCS s''est arr' + $ec + 't' + $e) }
        'muet' { return ('DCS n''a pas r' + $e + 'pondu') }
        'long' { return 'chargement trop long' }
        'change' { return ('la mission a chang' + $e) }
        'introuvable' { return 'mission introuvable' }
        'rien' { return ('rien ' + $a + ' annuler') }
        'annule' { return ('annul' + $e) }
        'preavis' { return ('pr' + $e + 'avis') }
        'regle-inconnue' { return ('r' + $eg + 'gle inconnue') }
        'regle-prise' { return ('r' + $e + 'glage pris') }
        'regle-non-ecrite' { return ('r' + $e + 'glage non ' + $e + 'crit') }
    }
    return $Cle
}

# ------------------------------------------------------------------ le dossier commande
function Get-PilDossier {
    param([string]$Instance)
    return [System.IO.Path]::Combine($Instance, 'Logs', 'ReadyRoom', 'commande')
}

function Test-PilChemin {
    param([string]$Instance)
    # vrai si le dossier commande existe et qu'aucun de l'instance, Logs, ReadyRoom ou commande n'est un lien ou une jonction
    $p = $Instance
    if (Test-EtatLien -Chemin $p) { return $false }
    foreach ($s in 'Logs', 'ReadyRoom', 'commande') {
        $p = [System.IO.Path]::Combine($p, $s)
        if (Test-EtatLien -Chemin $p) { return $false }
    }
    return [System.IO.Directory]::Exists($p)
}

function Initialize-PilDossier {
    param([string]$Instance)
    # cree <instance>\Logs\ReadyRoom\commande (l'interrupteur du hook), jamais a travers un lien ou une jonction
    $p = $Instance
    if (Test-EtatLien -Chemin $p) { return }
    foreach ($s in 'Logs', 'ReadyRoom', 'commande') {
        $p = [System.IO.Path]::Combine($p, $s)
        if (-not [System.IO.Directory]::Exists($p)) {
            if (Test-EtatLien -Chemin $p) { Write-PilLog 'dossier commande non cree : lien ou jonction'; return }          # un lien sans cible
            $null = [System.IO.Directory]::CreateDirectory($p)
        }
        elseif (Test-LienOuJonction -Chemin $p) { Write-PilLog 'dossier commande non cree : lien ou jonction'; return }
    }
    $ferme = [System.IO.Path]::Combine($p, 'ferme.txt')          # la case est cochee : un dossier ferme se rouvre
    if ([System.IO.File]::Exists($ferme)) { [System.IO.File]::Delete($ferme) }
}

# ------------------------------------------------------------------ les fichiers
function Read-PilTexte {
    param([string]$Chemin)
    $o = Read-EtatDebut -Chemin $Chemin -Max $script:PilLectureMax          # partage lecture, ecriture et retrait : le hook n'est jamais gene
    if ($null -eq $o) { return $null }
    return $script:PilUtf8.GetString([byte[]]$o)
}

function ConvertFrom-PilLigne {
    param($Texte, [string]$Tag, [int]$N)
    # les champs d'une ligne " TAG 1 ... fin " ; $null si elle est hors forme
    if ($null -eq $Texte) { return $null }
    $l = ([string]$Texte).TrimEnd([char[]]@("`r", "`n"))
    if ($l.IndexOf("`n") -ge 0) { return $null }
    $c = $l.Split([char]9)
    if (($c.Length -ne $N) -or ($c[0] -cne $Tag) -or ($c[1] -cne '1') -or ($c[$N - 1] -cne 'fin')) { return $null }
    return , $c
}

function Read-PilLigne {
    param([string]$Dossier, [string]$Nom, [string]$Tag, [int]$N)
    return ConvertFrom-PilLigne -Texte (Read-PilTexte -Chemin ([System.IO.Path]::Combine($Dossier, $Nom))) -Tag $Tag -N $N
}

function Write-PilFichier {
    param([string]$Dossier, [string]$Nom, [string]$Texte)
    # en deux temps : un fichier .tmp, puis le renommage
    $dest = [System.IO.Path]::Combine($Dossier, $Nom)
    $tmp = $dest + '.tmp'
    [System.IO.File]::WriteAllText($tmp, $Texte, $script:PilUtf8)
    if ([System.IO.File]::Exists($dest)) { [System.IO.File]::Delete($dest) }
    [System.IO.File]::Move($tmp, $dest)
}

function Write-PilSur {
    param([string]$Dossier, [string]$Nom, [string]$Texte)
    # comme Write-PilRegle : en deux temps et sans instant ou le fichier manque (un passage tue ne laisse jamais le vide), cinq essais
    $dest = [System.IO.Path]::Combine($Dossier, $Nom)
    $tmp = $dest + '.tmp'
    [System.IO.File]::WriteAllText($tmp, $Texte, $script:PilUtf8)
    for ($n = 1; ; $n++) {
        try {
            if ([System.IO.File]::Exists($dest)) { [System.IO.File]::Replace($tmp, $dest, [NullString]::Value) }
            else { [System.IO.File]::Move($tmp, $dest) }
            return
        }
        catch {
            if ($n -ge 5) { throw }
            [System.Threading.Thread]::Sleep(50)          # tenu le temps d'une lecture, ou pris par le hook entre-temps
        }
    }
}

function Remove-PilOrdre {
    param([string]$Dossier, [string]$Nom, [string]$Id, [string]$Etape = '')
    # retire ordre.txt, pris.txt ou annule.txt par renommage (le meme geste que la prise : un seul des deux gagne) ; vrai si l'ordre $Id est retire.
    # Ce qui a ete pris par le renommage n'est pas l'ordre attendu (ou plus a l'etape attendue) : il est remis.
    $source = [System.IO.Path]::Combine($Dossier, $Nom)
    $retire = $source + '.retire'
    try {
        if ([System.IO.File]::Exists($retire)) { [System.IO.File]::Delete($retire) }
        [System.IO.File]::Move($source, $retire)
    }
    catch { return $false }
    $t = Read-PilTexte -Chemin $retire
    $c = @()
    if ($null -ne $t) { $c = $t.TrimEnd([char[]]@("`r", "`n")).Split([char]9) }
    $bon = (($c.Length -gt 4) -and ($c[2] -ceq $Id))
    if ($bon -and ($Etape.Length -gt 0) -and ($c[4] -cne $Etape)) { $bon = $false }
    try {
        if ($bon) { [System.IO.File]::Delete($retire) }
        elseif (-not [System.IO.File]::Exists($source)) { [System.IO.File]::Move($retire, $source) }
    }
    catch { }
    return $bon
}

# ------------------------------------------------------------------ le suivi : ce que l'agent a depose et ce qu'il reste a rendre
function New-PilEntree {
    param([string]$Id, [string]$Type, [string]$Depose)
    return [pscustomobject]@{ Id = $Id; Type = $Type; Depose = $Depose; Dit = ''; Statut = ''; Detail = ''; Essai = ''; Rendu = '' }
}

function Read-PilSuivi {
    param([string]$Dossier)
    $res = New-Object System.Collections.ArrayList
    $t = Read-PilTexte -Chemin ([System.IO.Path]::Combine($Dossier, 'suivi.txt'))
    if ($null -ne $t) {
        foreach ($l in $t.Split([char]10)) {
            $c = ConvertFrom-PilLigne -Texte $l -Tag 'RRSUIVI' -N 11
            if ($null -eq $c) { continue }
            $null = $res.Add([pscustomobject]@{ Id = $c[2]; Type = $c[3]; Depose = $c[4]; Dit = $c[5]; Statut = $c[6]; Detail = $c[7]; Essai = $c[8]; Rendu = $c[9] })
        }
    }
    return , $res
}

function Save-PilSuivi {
    param([string]$Dossier, $Suivi)
    $f = [System.IO.Path]::Combine($Dossier, 'suivi.txt')
    if ($Suivi.Count -eq 0) {
        if ([System.IO.File]::Exists($f)) { [System.IO.File]::Delete($f) }
        return
    }
    $t = ''
    foreach ($x in $Suivi) { $t += (@('RRSUIVI', '1', $x.Id, $x.Type, $x.Depose, $x.Dit, $x.Statut, $x.Detail, $x.Essai, $x.Rendu, 'fin') -join "`t") + "`n" }
    Write-PilSur -Dossier $Dossier -Nom 'suivi.txt' -Texte $t
}

function Find-PilEntree {
    param($Suivi, [string]$Id)
    foreach ($x in $Suivi) { if ($x.Id -ceq $Id) { return $x } }
    return $null
}

function Set-PilResultat {
    param($Entree, [string]$Statut, [string]$Detail)
    if ($Entree.Statut.Length -gt 0) { return }          # un resultat se rend une fois
    $Entree.Statut = $Statut
    $Entree.Detail = $Detail
    Write-PilLog ('ordre ' + $Entree.Id + ' ' + (ConvertTo-OrdresMot -Valeur $Entree.Type) + ' : ' + $Statut)
}

function Get-PilAge {
    param([string]$Instant, [DateTime]$Maintenant)
    $d = ConvertTo-EtatDate -Texte $Instant
    if ($null -eq $d) { return [double]::MaxValue }
    return ($Maintenant - $d).TotalSeconds
}

# ------------------------------------------------------------------ DCS
function Test-PilArret {
    param([string]$Instance)
    # DCS est arrete, selon la meme table que l'etat envoye
    $logs = [System.IO.Path]::Combine($Instance, 'Logs')
    $log = [System.IO.Path]::Combine($logs, 'dcs.log')
    $ligne = Read-EtatFichier -Chemin ([System.IO.Path]::Combine($logs, 'ReadyRoom', 'etat', 'etat.txt'))
    $verrou = Get-EtatVerrou -Chemin $log
    $e = Get-EtatInstance -Ligne $ligne -Verrou $verrou -DernierLog $null -Maintenant ([DateTime]::UtcNow)
    return ($e.Etat -ceq 'dcs-arrete')
}

function Test-PilPilotable {
    param([string]$Instance)
    # le hook a donne signe de vie depuis 30 s au plus, avec une version qui sait piloter
    try {
        if (-not (Test-PilChemin -Instance $Instance)) { return $false }
        $c = Read-PilLigne -Dossier (Get-PilDossier -Instance $Instance) -Nom 'vie.txt' -Tag 'RRVIE' -N 5
        if ($null -eq $c) { return $false }
        $age = Get-PilAge -Instant $c[2] -Maintenant ([DateTime]::UtcNow)
        if (($age -gt $script:PilVieS) -or ($age -lt - 60)) { return $false }
        return ((New-Object System.Version($c[3])) -ge $script:PilNoyau)
    }
    catch { return $false }
}

# ------------------------------------------------------------------ la pause automatique (1.12.0)
function Test-PilRegle {
    param($Regle)
    # une des quatre valeurs, a la lettre (comparaison ordinale)
    return (($Regle -is [string]) -and ([Array]::IndexOf([string[]]$script:PilRegles, [string]$Regle) -ge 0))
}

function Read-PilRegle {
    param([string]$Instance)
    # la regle en place (regle.txt) ; dcs a defaut, illisible ou inconnue, comme le hook la lit
    try {
        if (Test-PilChemin -Instance $Instance) {
            $c = Read-PilLigne -Dossier (Get-PilDossier -Instance $Instance) -Nom 'regle.txt' -Tag 'RRREGLE' -N 4
            if (($null -ne $c) -and (Test-PilRegle $c[2])) { return $c[2] }
        }
    }
    catch { }
    return 'dcs'
}

function Get-PilPauseAuto {
    param([string]$Instance, $NoyauPose, $NoyauService)
    # ce que l'etat dit (pause_auto) : la regle, ou $null quand le hook ne sait pas encore la jouer : un signe de vie de 30 s au plus d'une version d'avant,
    # un noyau pose plus ancien, ou un noyau en service plus ancien ($NoyauService : $null quand DCS est arrete ou qu'on ne sait pas). DCS arrete ou sans
    # mission, la regle se dit donc aussi.
    foreach ($n in $NoyauPose, $NoyauService) {
        try { if (($null -ne $n) -and ((New-Object System.Version([string]$n)) -lt $script:PilNoyauPause)) { return $null } }
        catch { }
    }
    try {
        if (Test-PilChemin -Instance $Instance) {
            $c = Read-PilLigne -Dossier (Get-PilDossier -Instance $Instance) -Nom 'vie.txt' -Tag 'RRVIE' -N 5
            if ($null -ne $c) {
                $age = Get-PilAge -Instant $c[2] -Maintenant ([DateTime]::UtcNow)
                if (($age -le $script:PilVieS) -and ($age -ge - 60) -and ((New-Object System.Version($c[3])) -lt $script:PilNoyauPause)) { return $null }
            }
        }
    }
    catch { }
    return (Read-PilRegle -Instance $Instance)
}

function Write-PilRegle {
    param([string]$Dossier, [string]$Regle)
    # en deux temps, et sans instant ou le fichier manque : le hook le lit chaque seconde, une absence vaudrait " dcs " et ferait un changement de regle
    $dest = [System.IO.Path]::Combine($Dossier, 'regle.txt')
    $tmp = $dest + '.tmp'
    [System.IO.File]::WriteAllText($tmp, ((@('RRREGLE', '1', $Regle, 'fin') -join "`t") + "`n"), $script:PilUtf8)
    if (-not [System.IO.File]::Exists($dest)) { [System.IO.File]::Move($tmp, $dest); return }
    for ($n = 1; ; $n++) {
        try { [System.IO.File]::Replace($tmp, $dest, [NullString]::Value); return }
        catch {
            if ($n -ge 5) { throw }
            [System.Threading.Thread]::Sleep(50)          # le hook le tient le temps d'une lecture
        }
    }
}

# ------------------------------------------------------------------ les envois
function Get-PilDelai {
    $d = $script:PilDelaiPostS
    if (Test-OrdresCeder) { $d = $script:PilDelaiCedeS }
    return [Math]::Min([double]$d, $script:OrdresPostFinS - $script:Debut.Elapsed.TotalSeconds)
}

function Send-PilStatut {
    param([string]$Id, [string]$Statut, [string]$Detail)
    # un POST sur la route des resultats ; rend le code (0 sans reponse), ou -1 s'il n'est pas parti
    $base = Get-OrdresAdresse -AdresseRrlog $script:PilCfg.Adresse
    $delai = Get-PilDelai
    if (($null -eq $base) -or ($delai -lt $script:OrdresPostMinS)) { return -1 }
    if (($script:PilPostes -gt 0) -and (Test-OrdresCeder)) { return -1 }          # entre deux POST : le signal de cession arrete le suivi
    $script:PilPostes++
    $version = Get-OrdresVersion -Paquet $script:PilPaquet
    $json = '{"statut":"' + $Statut + '","detail":"' + (ConvertTo-OrdresJsonTexte -Texte $Detail) + '","version":"' + (ConvertTo-OrdresJsonTexte -Texte $version) + '"}'
    $appels = $script:OrdresAppels
    $r = Invoke-OrdresRequete -Methode 'POST' -Adresse ($base + '/' + $Id) -Cfg $script:PilCfg -Version $version -Json $json -DelaiS $delai
    $script:OrdresAppels = $appels          # le compte du canal ne porte que les ordres
    return $r.Code
}

function Send-PilResultats {
    param([string]$Dossier, $Suivi)
    # les resultats en attente : rendus une fois ; sans reponse, au passage suivant, 15 min au plus
    $maintenant = [DateTime]::UtcNow
    foreach ($x in @($Suivi)) {
        if ($x.Rendu.Length -gt 0) {
            if ((Get-PilAge -Instant $x.Rendu -Maintenant $maintenant) -gt $script:PilEssaiS) { $Suivi.Remove($x); Save-PilSuivi -Dossier $Dossier -Suivi $Suivi }
            continue
        }
        if ($x.Statut.Length -eq 0) { continue }
        if (($x.Essai.Length -gt 0) -and ((Get-PilAge -Instant $x.Essai -Maintenant $maintenant) -gt $script:PilEssaiS)) {
            Write-PilLog ('resultat de ' + $x.Id + ' : abandonne apres 15 min sans reponse')
            $Suivi.Remove($x)
            Save-PilSuivi -Dossier $Dossier -Suivi $Suivi
            continue
        }
        if ($script:PilEssayes.ContainsKey($x.Id)) { continue }
        $code = Send-PilStatut -Id $x.Id -Statut $x.Statut -Detail $x.Detail
        if ($code -lt 0) { continue }
        if ($code -eq 0) {
            $script:PilEssayes[$x.Id] = $true
            if ($x.Essai.Length -eq 0) { $x.Essai = Format-EtatDate -Date $maintenant }
            Write-PilLog ('resultat de ' + $x.Id + ' : aucune reponse, au passage suivant')
        }
        else {
            $x.Rendu = Format-EtatDate -Date $maintenant          # garde 15 min : un ordre remis une seconde fois n'est pas rejoue
            if (($code -ne 200) -and ($code -ne 201) -and ($code -ne 404)) { Write-PilLog ('resultat de ' + $x.Id + ' : reponse ' + $code + ', pas de nouvel essai') }
        }
        Save-PilSuivi -Dossier $Dossier -Suivi $Suivi
    }
}

# ------------------------------------------------------------------ le suivi d'une instance
function Import-PilResultats {
    param([string]$Dossier, $Suivi)
    # resultat.txt est pris par renommage (le hook y ajoute par le meme geste), lu, puis efface une fois le suivi ecrit
    $source = [System.IO.Path]::Combine($Dossier, 'resultat.txt')
    $lu = [System.IO.Path]::Combine($Dossier, 'resultat.lu')
    if (-not [System.IO.File]::Exists($lu)) {
        if (-not [System.IO.File]::Exists($source)) { return }
        try { [System.IO.File]::Move($source, $lu) } catch { return }
    }
    $t = Read-PilTexte -Chemin $lu
    if ($null -eq $t) { return }
    foreach ($l in $t.Split([char]10)) {
        $c = ConvertFrom-PilLigne -Texte $l -Tag 'RRRESULTAT' -N 6
        if (($null -eq $c) -or ($c[2] -notmatch '\A[A-Za-z0-9-]{1,64}\z') -or (@('fait', 'refuse', 'echec') -cnotcontains $c[3])) { continue }
        $x = Find-PilEntree -Suivi $Suivi -Id $c[2]
        $depot = Read-DepListe -Dossier $Dossier
        $l = Find-DepLigne -Liste $depot -Id $c[2]
        if (($null -ne $x) -and ($null -ne $l) -and ($x.Statut.Length -eq 0)) {
            # un depot ou une suppression : la reponse du hook n'est qu'un pas, rangee avec sa ligne
            $l.Statut = $c[3]
            $l.Detail = $c[4]
            Save-DepListe -Dossier $Dossier -Liste $depot
            continue
        }
        if ($null -eq $x) {
            $x = New-PilEntree -Id $c[2] -Type '' -Depose (Format-EtatDate -Date ([DateTime]::UtcNow))
            $null = $Suivi.Add($x)
        }
        Set-PilResultat -Entree $x -Statut $c[3] -Detail $c[4]
    }
    Save-PilSuivi -Dossier $Dossier -Suivi $Suivi
    [System.IO.File]::Delete($lu)
}

function Update-PilInstance {
    param($Instance, [switch]$Canal)
    if (-not (Test-PilChemin -Instance $Instance.Chemin)) { return }
    $d = Get-PilDossier -Instance $Instance.Chemin
    $suivi = Read-PilSuivi -Dossier $d
    # dans l'ordre ou le hook avance (ordre, prise, pris, resultat) : ce qui quitte un fichier est deja dans le suivant
    $ordre = Read-PilLigne -Dossier $d -Nom 'ordre.txt' -Tag 'RRORDRE' -N 12
    $enPrise = ([System.IO.File]::Exists([System.IO.Path]::Combine($d, 'prise.txt')) -or [System.IO.File]::Exists([System.IO.Path]::Combine($d, 'pris.tenu')))
    $pris = Read-PilLigne -Dossier $d -Nom 'pris.txt' -Tag 'RRPRIS' -N $script:PilChamps
    $annule = Read-PilLigne -Dossier $d -Nom 'annule.txt' -Tag 'RRANNULE' -N 6
    Import-PilResultats -Dossier $d -Suivi $suivi
    if (($null -ne $pris) -and ($pris[4] -cne 'rendre') -and ($null -eq (Find-PilEntree -Suivi $suivi -Id $pris[2]))) {
        # un ordre pris dont le suivi manque : le passage reprend la main par les fichiers
        $null = $suivi.Add((New-PilEntree -Id $pris[2] -Type $pris[3] -Depose $pris[5]))
    }

    $arrete = $null
    $change = $false
    foreach ($x in @($suivi)) {
        if (($x.Statut.Length -gt 0) -or (Test-DepType $x.Type)) { continue }
        if ($null -eq $arrete) { $arrete = Test-PilArret -Instance $Instance.Chemin }
        $maintenant = [DateTime]::UtcNow
        $age = Get-PilAge -Instant $x.Depose -Maintenant $maintenant
        $muet = Get-PilTexte 'muet'
        if ($arrete) { $muet = Get-PilTexte 'sest-arrete' }
        $vu = $true
        if ($x.Type -ceq 'pause-auto') {
            # joue a sa reception : sans resultat, le passage a ete coupe avant
            Set-PilResultat -Entree $x -Statut 'echec' -Detail (Get-PilTexte 'regle-non-ecrite'); $change = $true
        }
        elseif ($x.Type -ceq 'mission-annuler') {
            if (($null -ne $annule) -and ($annule[2] -ceq $x.Id)) {
                if (($arrete -or ($age -ge $script:PilPriseS)) -and (Remove-PilOrdre -Dossier $d -Nom 'annule.txt' -Id $x.Id)) { Set-PilResultat -Entree $x -Statut 'echec' -Detail $muet; $change = $true }
            }
            else { $vu = $false }
        }
        elseif (($null -ne $pris) -and ($pris[2] -ceq $x.Id)) {
            $etape = $pris[4]
            $trop = $false
            $raison = $muet
            if ($arrete) { $trop = $true }
            elseif ($etape -ceq 'preavis') {
                $fin = ConvertTo-EtatDate -Texte $pris[6]
                if (($null -ne $fin) -and (($maintenant - $fin).TotalSeconds -ge $script:PilChargementS)) { $trop = $true }
            }
            elseif ((Get-PilAge -Instant $pris[5] -Maintenant $maintenant) -ge $script:PilChargementS) {
                $trop = $true
                if ($etape -ceq 'chargement') { $raison = Get-PilTexte 'long' }
            }
            if ($trop) {
                if (Remove-PilOrdre -Dossier $d -Nom 'pris.txt' -Id $x.Id -Etape $etape) { Set-PilResultat -Entree $x -Statut 'echec' -Detail $raison; $change = $true }
            }
            elseif (($etape -ceq 'preavis') -or ($etape -ceq 'chargement')) {
                $dit = $etape
                if ($etape -ceq 'preavis') { $dit = Get-PilTexte 'preavis' }
                if (($x.Dit -cne $etape) -and ((Send-PilStatut -Id $x.Id -Statut 'en-cours' -Detail $dit) -ge 0)) { $x.Dit = $etape; $change = $true }
            }
        }
        elseif (($null -ne $ordre) -and ($ordre[2] -ceq $x.Id)) {
            if (($arrete -or ($age -ge $script:PilPriseS)) -and (Remove-PilOrdre -Dossier $d -Nom 'ordre.txt' -Id $x.Id)) { Set-PilResultat -Entree $x -Statut 'echec' -Detail $muet; $change = $true }
        }
        elseif ($enPrise) {
            if ($age -ge $script:PilChargementS) { Set-PilResultat -Entree $x -Statut 'echec' -Detail $muet; $change = $true }
        }
        else { $vu = $false }
        if ($vu) { $script:PilAbsents.Remove($x.Id) }
        elseif ($age -gt $script:PilPriseS) {
            # plus aucun fichier ne porte l'ordre (efface au demarrage de DCS ou trop vieux) : il ne peut plus etre joue ; vu deux fois, a 1 s d'ecart
            if (-not $script:PilAbsents.ContainsKey($x.Id)) { $script:PilAbsents[$x.Id] = $maintenant }
            elseif (($maintenant - $script:PilAbsents[$x.Id]).TotalSeconds -ge 1) { Set-PilResultat -Entree $x -Statut 'echec' -Detail $muet; $change = $true }
        }
    }
    if ($change) { Save-PilSuivi -Dossier $d -Suivi $suivi }
    if (-not $script:PilArretEnCours) { Update-DepInstance -Instance $Instance -Dossier $d -Suivi $suivi -Canal $Canal.IsPresent -Ordre $ordre -Pris $pris -EnPrise $enPrise }
    Send-PilResultats -Dossier $d -Suivi $suivi
}

# ------------------------------------------------------------------ la liste des missions
function ConvertTo-PilListeJson {
    param([string]$Cle, [string]$Texte, [bool]$Bot)
    # le corps du POST missions, ou $null si missions.txt est hors forme ; 100 missions et 64 Kio au plus
    $l = @($Texte.Split([char]10) | Where-Object { $_.Length -gt 0 })
    if ($l.Count -eq 0) { return $null }
    $t = ConvertFrom-PilLigne -Texte $l[0] -Tag 'RRMISSIONS' -N 5
    if ($null -eq $t) { return $null }
    $cours = $null
    if ($t[2] -match '\A[A-Za-z0-9-]{1,64}\z') { $cours = $t[2] }
    $tronquee = ($t[3] -ceq '1')
    $m = New-Object System.Collections.ArrayList
    for ($i = 1; $i -lt $l.Count; $i++) {
        $c = $l[$i].TrimEnd("`r").Split([char]9)
        if (($c.Length -ne 3) -or ($c[2] -cne 'fin') -or ($c[0] -notmatch '\A[A-Za-z0-9-]{1,64}\z')) { continue }
        if ($m.Count -ge 100) { $tronquee = $true; break }
        $nom = [regex]::Match($c[1], '[^/\\]*\z').Value
        $null = $m.Add('{"id":' + (ConvertTo-EtatJsonTexte $c[0]) + ',"nom":' + (ConvertTo-EtatJsonTexte (Limit-EtatTexte -Texte $nom)) + '}')
    }
    while ($true) {
        $gestionnaire = ''          # la cle n'est la que si DCSServerBot est pose
        if ($Bot) { $gestionnaire = ',"gestionnaire":"dcsserverbot"' }
        $json = '{"format":1,"instance":' + (ConvertTo-EtatJsonTexte $Cle) + ',"en_cours":' + (ConvertTo-EtatJsonTexte $cours) + ',"tronquee":' + ([string]$tronquee).ToLowerInvariant() +
            $gestionnaire + ',"missions":[' + (@($m.ToArray()) -join ',') + ']}'
        if (($script:PilUtf8.GetByteCount($json) -le $script:PilCorpsMax) -or ($m.Count -eq 0)) { return $json }
        $m.RemoveAt($m.Count - 1)
        $tronquee = $true
    }
}

function Send-PilListes {
    # la liste de chaque instance, au premier releve du passage et quand missions.txt change (la mission en cours comprise)
    if ($script:PilListeArret) { return }
    $base = Get-OrdresAdresse -AdresseRrlog $script:PilCfg.Adresse
    if ($null -eq $base) { return }
    $adresse = $base.Substring(0, $base.Length - 'ordres'.Length) + 'missions'
    foreach ($i in $script:PilInstances) {
        if ($script:PilListeArret) { return }
        if (-not (Test-PilChemin -Instance $i.Chemin)) { continue }
        $texte = Read-PilTexte -Chemin ([System.IO.Path]::Combine((Get-PilDossier -Instance $i.Chemin), 'missions.txt'))
        if ($null -eq $texte) { continue }
        $bot = Test-DepBot -Instance $i.Chemin
        $recu = $texte          # ce qui est retenu comme recu : la liste, et le bot quand il est la (son arrivee ou son depart la change)
        if ($bot) { $recu += 'dcsserverbot' }
        if (($script:PilListes[$i.Nom] -ceq $recu) -or ($i.Nom.Length -gt 64)) { continue }
        $e = $script:PilListesEssai[$i.Nom]
        if (($null -ne $e) -and (($script:Debut.Elapsed.TotalSeconds - $e) -lt $script:PilListeRepriseS)) { continue }
        $json = ConvertTo-PilListeJson -Cle $i.Nom -Texte $texte -Bot $bot
        $delai = Get-PilDelai
        if (($null -eq $json) -or ($delai -lt $script:OrdresPostMinS)) { continue }
        if (($script:PilPostes -gt 0) -and (Test-OrdresCeder)) { return }
        $script:PilPostes++
        $version = Get-OrdresVersion -Paquet $script:PilPaquet
        $appels = $script:OrdresAppels
        $r = Invoke-OrdresRequete -Methode 'POST' -Adresse $adresse -Cfg $script:PilCfg -Version $version -Json $json -DelaiS $delai
        $script:OrdresAppels = $appels
        $code = $r.Code
        if ($code -eq 200) { $script:PilListes[$i.Nom] = $recu; $script:PilListesEssai.Remove($i.Nom) }
        elseif (($code -eq 404) -or ($code -eq 401) -or ($code -eq 403)) {
            $script:PilListeArret = $true
            Write-PilLog ('liste des missions : reponse ' + $code + ', plus d envoi dans ce passage')
        }
        elseif (($code -eq 413) -or ($code -eq 422)) {
            $script:PilListes[$i.Nom] = $recu
            Write-PilLog ('liste des missions : reponse ' + $code + ', cette liste ne repart pas')
        }
        else {
            $script:PilListesEssai[$i.Nom] = $script:Debut.Elapsed.TotalSeconds
            if (-not $script:PilDit.ContainsKey('liste')) { $script:PilDit['liste'] = $true; Write-PilLog ('liste des missions non recue (' + $code + ')') }
        }
    }
}

# ------------------------------------------------------------------ les moments
function Invoke-PilDepart {
    param($Cfg, [string]$Paquet, [string]$Config)
    # au depart du passage, case cochee : l'interrupteur des hooks. Jamais une erreur ne sort d'ici.
    try {
        $script:PilCfg = $Cfg
        $script:PilPaquet = $Paquet
        $script:PilConfig = $Config
        $script:PilFermee = $false
        $script:PilDecochee = $false
        $script:PilInstances = @(Get-InstancesAvecAgent -Racine (Get-RacineSavedGames -Cfg $Cfg) -DossierEnregistrements $Cfg.Dossier)
        foreach ($i in $script:PilInstances) {
            try { Initialize-PilDossier -Instance $i.Chemin }
            catch { Write-PilErreur $_.Exception }
            try {
                if (Test-PilChemin -Instance $i.Chemin) {
                    Clear-DepProvisoires -Instance $i.Chemin -Dossier (Get-PilDossier -Instance $i.Chemin)
                    Clear-DepCorbeille -Instance $i.Chemin -Dossier (Get-PilDossier -Instance $i.Chemin)
                }
            }
            catch { Write-PilErreur $_.Exception }
        }
    }
    catch { Write-PilErreur $_.Exception }
}

function Read-PilCase {
    # la case " Piloter le serveur ", relue : cochee, decochee (la configuration est lue), ou illisible
    try {
        if ([bool](Get-ConfigurationEnvoi -Chemin $script:PilConfig).PilotageServeur) { return 'cochee' }
        return 'decochee'
    }
    catch { return 'illisible' }
}

function Test-PilCase {
    # une configuration illisible a cet instant vaut case decochee pour le pilotage (pas pour la regle de la pause automatique)
    return ((Read-PilCase) -ceq 'cochee')
}

function Invoke-PilSuivi {
    param([switch]$Canal, [switch]$Fin)          # $Canal : a cote du canal ouvert, un telechargement peut commencer ; $Fin : le canal est ferme
    # pris.txt et resultat.txt de chaque instance, puis la liste : par un POST a cote, sans toucher au GET. La case est relue d'abord : decochee, ce qui n'est
    # pas joue est retire et rendu, et la configuration du passage le dit (en-tetes du GET suivant, types d'ordres, pilotable). Jamais une erreur ne sort d'ici.
    if ($null -eq $script:PilCfg) { return }
    $script:PilPostes = 0
    if (($null -ne $script:DepCours) -and (-not $script:DepCours.Etat.Fin) -and ($Fin -or (Test-OrdresCeder))) { Stop-DepTransfert }
    if (-not $script:PilDecochee) {          # relue tant qu'elle n'a pas ete lue decochee
        $case = Read-PilCase
        if ($case -ceq 'decochee') { $script:PilDecochee = $true }
        if ((-not $script:PilFermee) -and ($case -cne 'cochee')) {
            $script:PilFermee = $true
            $script:PilCfg.PilotageServeur = $false
        }
    }
    $n = 0
    foreach ($i in $script:PilInstances) {
        # entre deux instances, le signal de cession arrete le suivi ; case decochee, le retrait local va toujours au bout (seuls les POST attendent)
        if ((-not $script:PilFermee) -and ($n -gt 0) -and (Test-OrdresCeder)) { break }
        $n++
        try {
            if ($script:PilFermee) { Close-PilInstance -Instance $i }
            else { Update-PilInstance -Instance $i -Canal:($Canal -and (-not $Fin)) }
        }
        catch { Write-PilErreur $_.Exception }
    }
    if ($script:PilFermee) { return }          # plus de liste
    try { Send-PilListes }
    catch { Write-PilErreur $_.Exception }
}

function Test-PilConnu {
    param([string]$Id)
    # l'ordre est deja depose ou rendu : il ne se traite pas une seconde fois
    foreach ($i in $script:PilInstances) {
        if (-not (Test-PilChemin -Instance $i.Chemin)) { continue }
        if ($null -ne (Find-PilEntree -Suivi (Read-PilSuivi -Dossier (Get-PilDossier -Instance $i.Chemin)) -Id $Id)) { return $true }
    }
    return $false
}

# ------------------------------------------------------------------ un ordre recu
function Get-PilValeur {
    param($X, [string]$Nom)
    $p = $X.PSObject.Properties[$Nom]
    if ($null -eq $p) { return $null }
    return $p.Value
}

function ConvertTo-PilChaine {
    param($V, [int]$Max)
    # un champ d'une ligne : ni tabulation ni saut de ligne ; PowerShell 7 rend une date ISO de ConvertFrom-Json en DateTime
    if ($null -eq $V) { return '' }
    if ($V -is [DateTime]) { $V = Format-EtatDate -Date ([DateTime]$V) }
    $t = [regex]::Replace([string]$V, '[\t\r\n]', ' ')
    if ($t.Length -gt $Max) {
        $n = $Max
        if ([char]::IsHighSurrogate($t[$n - 1])) { $n-- }
        $t = $t.Substring(0, $n)
    }
    return $t
}

function ConvertTo-PilDepuis {
    param($V)
    # attendue_depuis, en instant UTC ; '' si absent ; $null si ce n'est pas une date
    if (($null -eq $V) -or (($V -is [string]) -and ($V.Length -eq 0))) { return '' }
    if ($V -is [DateTime]) { return (Format-EtatDate -Date ([DateTime]$V)) }
    $d = [DateTimeOffset]::MinValue
    if ([DateTimeOffset]::TryParse([string]$V, [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::AssumeUniversal, [ref]$d)) { return (Format-EtatDate -Date $d.UtcDateTime) }
    return $null
}

function New-PilRefus {
    param([string]$Detail)
    return [pscustomobject]@{ Statut = 'refuse'; Detail = $Detail; Installee = $false }
}

function Invoke-PilOrdre {
    param($X, [string]$Id, [string]$Type, [double]$RecuS)
    # un ordre de mission : depose pour le hook, sans attendre. Rend $null (depose, ou resultat range dans le suivi, qui le rendra), ou { Statut ; Detail }
    # a rendre tout de suite (case decochee, instance inconnue). Une erreur sort : le canal rend " echec ".
    if ($script:PilFermee -or (-not (Test-PilCase))) { return (New-PilRefus (Get-PilTexte 'refuse-serveur')) }          # relue : decochee entre-temps
    $nom = Get-PilValeur $X 'instance'
    $inst = $null
    foreach ($i in $script:PilInstances) { if (($nom -is [string]) -and ($i.Nom -ieq $nom)) { $inst = $i; break } }
    if (($null -eq $inst) -or (-not (Test-PilChemin -Instance $inst.Chemin))) { return (New-PilRefus (Get-PilTexte 'pret')) }

    Update-PilInstance -Instance $inst          # ce qui est fini se range avant de regarder si l'instance est libre
    $d = Get-PilDossier -Instance $inst.Chemin
    $suivi = Read-PilSuivi -Dossier $d
    $maintenant = Format-EtatDate -Date ([DateTime]::UtcNow)
    $x1 = New-PilEntree -Id $Id -Type $Type -Depose $maintenant
    $null = $suivi.Add($x1)
    $rendre = {
        param([string]$Statut, [string]$Detail)
        Set-PilResultat -Entree $x1 -Statut $Statut -Detail $Detail
        Save-PilSuivi -Dossier $d -Suivi $suivi
        Send-PilResultats -Dossier $d -Suivi $suivi
    }

    if (($script:Debut.Elapsed.TotalSeconds - $RecuS) -gt $script:PilTenuS) { & $rendre 'refuse' (Get-PilTexte 'tard'); return $null }

    if ($Type -ceq 'pause-auto') {
        # la regle de la pause automatique : ni ordre.txt ni suivi du hook ; DCS arrete ou sans mission ne l'empeche pas, l'instance n'est pas occupee
        $regle = Get-PilValeur $X 'regle'
        if (-not (Test-PilRegle $regle)) { & $rendre 'refuse' (Get-PilTexte 'regle-inconnue'); return $null }
        Save-PilSuivi -Dossier $d -Suivi $suivi          # avant l'ecriture : un ordre joue a toujours son suivi, il n'est pas rejoue
        try { Write-PilRegle -Dossier $d -Regle $regle }
        catch {
            Write-PilErreur $_.Exception
            & $rendre 'echec' (Get-PilTexte 'regle-non-ecrite')
            return $null
        }
        & $rendre 'fait' (Get-PilTexte 'regle-prise')
        return $null
    }

    if (Test-DepType $Type) {
        $r = Invoke-DepOrdre -X $X -Instance $inst -Dossier $d -Suivi $suivi -Entree $x1
        if ($null -ne $r) { & $rendre $r[0] $r[1] }
        return $null
    }

    if ($Type -ceq 'mission-annuler') {
        $cible = Get-PilValeur $X 'annule'
        if (($cible -isnot [string]) -or ($cible -notmatch '\A[A-Za-z0-9-]{1,64}\z')) { & $rendre 'refuse' (Get-PilTexte 'rien'); return $null }
        $vise = Find-PilEntree -Suivi $suivi -Id $cible
        if (($null -ne $vise) -and (Test-DepType $vise.Type)) { & $rendre 'refuse' (Get-PilTexte 'rien'); return $null }          # un depot ne s'annule pas
        $ordre = Read-PilLigne -Dossier $d -Nom 'ordre.txt' -Tag 'RRORDRE' -N 12
        $pris = $false
        if (($null -ne $ordre) -and ($ordre[2] -ceq $cible)) {
            if (Remove-PilOrdre -Dossier $d -Nom 'ordre.txt' -Id $cible) {
                # pas encore pris : l'agent le retire et rend les deux
                $x0 = Find-PilEntree -Suivi $suivi -Id $cible
                if ($null -ne $x0) { Set-PilResultat -Entree $x0 -Statut 'refuse' -Detail (Get-PilTexte 'annule') }
                & $rendre 'fait' (Get-PilTexte 'annule')
                return $null
            }
            $pris = $true          # le hook vient de le prendre : il repondra
        }
        $p = Read-PilLigne -Dossier $d -Nom 'pris.txt' -Tag 'RRPRIS' -N $script:PilChamps
        if (($null -ne $p) -and ($p[2] -ceq $cible) -and ($p[4] -ceq 'preavis')) { $pris = $true }
        if ((-not $pris) -or [System.IO.File]::Exists([System.IO.Path]::Combine($d, 'annule.txt'))) { & $rendre 'refuse' (Get-PilTexte 'rien'); return $null }
        Save-PilSuivi -Dossier $d -Suivi $suivi
        Write-PilFichier -Dossier $d -Nom 'annule.txt' -Texte ((@('RRANNULE', '1', $Id, $cible, $maintenant, 'fin') -join "`t") + "`n")
        return $null
    }

    if (Test-PilArret -Instance $inst.Chemin) { & $rendre 'refuse' (Get-PilTexte 'arrete'); return $null }
    if (-not (Test-PilPilotable -Instance $inst.Chemin)) { & $rendre 'refuse' (Get-PilTexte 'pret'); return $null }
    $occupe = ([System.IO.File]::Exists([System.IO.Path]::Combine($d, 'ordre.txt')) -or [System.IO.File]::Exists([System.IO.Path]::Combine($d, 'pris.txt')))
    foreach ($y in $suivi) { if (($y.Id -cne $Id) -and ($y.Statut.Length -eq 0) -and (@('mission-annuler', 'pause-auto', 'mission-deposer') -cnotcontains $y.Type)) { $occupe = $true } }
    if ($occupe) { & $rendre 'refuse' (Get-PilTexte 'tard'); return $null }          # un ordre de mission a la fois par instance

    $mission = ''
    if ($Type -ceq 'mission-charger') {
        $m = Get-PilValeur $X 'mission'
        if (($m -isnot [string]) -or ($m -notmatch '\A[A-Za-z0-9-]{1,64}\z')) { & $rendre 'refuse' (Get-PilTexte 'introuvable'); return $null }
        $mission = $m
    }
    $depuis = ConvertTo-PilDepuis (Get-PilValeur $X 'attendue_depuis')
    if ($null -eq $depuis) { & $rendre 'refuse' (Get-PilTexte 'change'); return $null }
    $attendue = ConvertTo-PilChaine (Get-PilValeur $X 'attendue') 200
    $preavis = 60          # le defaut du contrat, pour une valeur qui n'est pas un nombre
    $v = Get-PilValeur $X 'preavis_s'
    if ($null -eq $v) { $preavis = 0 }
    elseif (($v -is [int]) -or ($v -is [long]) -or ($v -is [double]) -or ($v -is [decimal])) { $preavis = [int][Math]::Max(0, [Math]::Min(300, [double]$v)) }
    $texte = ConvertTo-PilChaine (Get-PilValeur $X 'preavis_texte') $script:PilTexteMax

    Save-PilSuivi -Dossier $d -Suivi $suivi          # avant le depot : un ordre depose a toujours son suivi
    Write-PilFichier -Dossier $d -Nom 'ordre.txt' -Texte ((@('RRORDRE', '1', $Id, $Type, $maintenant, $mission, $attendue, $depuis, [string]$preavis, '', $texte, 'fin') -join "`t") + "`n")
    Write-PilLog ('ordre ' + $Id + ' ' + (ConvertTo-OrdresMot -Valeur $Type) + ' : depose')
    return $null
}

# ------------------------------------------------------------------ la case decochee
function Close-PilInstance {
    param($Instance)
    # la case est decochee : ferme.txt d'abord (le hook ne joue plus rien), puis ce qui n'est pas joue est retire par renommage et rendu " refuse sur le
    # serveur " (ordre, preavis dans pris.txt ou pris.tenu, annulation). Le dossier et suivi.txt restent tant qu'un resultat n'est pas rendu ou qu'un
    # chargement n'est pas conclu, 15 min au plus ; avec " ordres " : false, rien ne peut etre rendu : le dossier part aussitot.
    if (-not (Test-PilChemin -Instance $Instance.Chemin)) { return }
    $d = Get-PilDossier -Instance $Instance.Chemin
    $maintenant = [DateTime]::UtcNow
    $depuis = $null
    $f = Read-PilLigne -Dossier $d -Nom 'ferme.txt' -Tag 'RRFERME' -N 4
    if ($null -ne $f) { $depuis = ConvertTo-EtatDate -Texte $f[2] }
    if ($null -eq $depuis) {
        try {
            Write-PilFichier -Dossier $d -Nom 'ferme.txt' -Texte ((@('RRFERME', '1', (Format-EtatDate -Date $maintenant), 'fin') -join "`t") + "`n")
            $depuis = $maintenant
        }
        catch { Write-PilErreur $_.Exception }          # sans ferme.txt, le dossier part aussitot : c'est alors sa disparition qui arrete le hook
    }
    # la regle s'efface des que la case est lue decochee, meme si le dossier attend : recochee, elle repart de dcs
    $regle = [System.IO.Path]::Combine($d, 'regle.txt')
    if ($script:PilDecochee) { try { [System.IO.File]::Delete($regle) } catch { Write-PilErreur $_.Exception } }
    # les changements de la liste de DCS que le hook refait (1.13.0) : pareil, ils partent des que la case est lue decochee
    $liste = [System.IO.Path]::Combine($d, 'liste.txt')
    if ($script:PilDecochee) {
        foreach ($nom in 'liste.txt', 'liste.avant', 'lancement.txt', 'parti.txt', 'parti.pris') { try { [System.IO.File]::Delete([System.IO.Path]::Combine($d, $nom)) } catch { Write-PilErreur $_.Exception } }
    }
    $suivi = Read-PilSuivi -Dossier $d
    $retires = @()
    $ordre = Read-PilLigne -Dossier $d -Nom 'ordre.txt' -Tag 'RRORDRE' -N 12
    if (($null -ne $ordre) -and (Remove-PilOrdre -Dossier $d -Nom 'ordre.txt' -Id $ordre[2])) { $retires += $ordre[2] }
    foreach ($nom in 'pris.txt', 'pris.tenu') {          # dans l'ordre ou le hook avance
        $pris = Read-PilLigne -Dossier $d -Nom $nom -Tag 'RRPRIS' -N $script:PilChamps
        if (($null -ne $pris) -and ($pris[4] -ceq 'preavis') -and (Remove-PilOrdre -Dossier $d -Nom $nom -Id $pris[2] -Etape 'preavis')) { $retires += $pris[2] }
    }
    Import-PilResultats -Dossier $d -Suivi $suivi
    $annule = Read-PilLigne -Dossier $d -Nom 'annule.txt' -Tag 'RRANNULE' -N 6
    if (($null -ne $annule) -and (Remove-PilOrdre -Dossier $d -Nom 'annule.txt' -Id $annule[2])) { $retires += $annule[2] }
    Close-DepInstance -Instance $Instance -Dossier $d -Suivi $suivi -Retires $retires
    foreach ($id in $retires) {
        $x = Find-PilEntree -Suivi $suivi -Id $id
        if ($null -eq $x) { $x = New-PilEntree -Id $id -Type '' -Depose (Format-EtatDate -Date $maintenant); $null = $suivi.Add($x) }
        Set-PilResultat -Entree $x -Statut 'refuse' -Detail (Get-PilTexte 'refuse-serveur')
    }
    if ($script:PilCfg.Ordres -and ($null -ne $depuis)) {
        Save-PilSuivi -Dossier $d -Suivi $suivi
        Update-PilInstance -Instance $Instance          # ce qui etait lance se suit et se rend comme d'habitude
        $attend = $false
        foreach ($x in (Read-PilSuivi -Dossier $d)) { if ($x.Rendu.Length -eq 0) { $attend = $true } }
        foreach ($nom in 'prise.txt', 'pris.tenu', 'pris.txt', 'resultat.txt', 'resultat.lu') {
            if ([System.IO.File]::Exists([System.IO.Path]::Combine($d, $nom))) { $attend = $true }
        }
        if ($attend -and (($maintenant - $depuis).TotalSeconds -lt $script:PilFermeS)) { return }
    }
    # configuration illisible : le dossier qui porte une regle ou des changements de la liste reste, ferme ; le passage suivant le rouvre, ou le retire si la
    # case est lue decochee
    if ((-not $script:PilDecochee) -and ([System.IO.File]::Exists($regle) -or [System.IO.File]::Exists($liste))) { return }
    Remove-CommandeDossier -Instance $Instance.Chemin
}

function Invoke-PilExtinction {
    param($Cfg, [string]$Paquet, [string]$Config)
    # au depart du passage, la case decochee et un dossier commande qui existe encore. Jamais une erreur ne sort d'ici.
    try {
        $script:PilCfg = $Cfg
        $script:PilPaquet = $Paquet
        $script:PilConfig = $Config
        $script:PilFermee = $true
        $script:PilDecochee = $true          # la configuration de ce passage est lue : la case y est decochee
        $script:PilInstances = @(Get-InstancesAvecAgent -Racine (Get-RacineSavedGames -Cfg $Cfg) -DossierEnregistrements $Cfg.Dossier)
        Invoke-PilSuivi
    }
    catch { Write-PilErreur $_.Exception }
}
