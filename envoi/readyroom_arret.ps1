<#
readyroom_arret.ps1 -- v1.14.0 -- 31 decembre 2026
Arreter la machine depuis la Ready Room (ordres machine-arreter et machine-annuler). Il est charge par '.' (dot-source) par readyroom_envoi.ps1 quand la case
" Arreter la machine depuis la Ready Room " est cochee (cle arret_machine, avec pilotage_serveur), ou quand un ordre d'arret est note a cote de lui. Ce fichier
ne s'execute pas seul.

Le preavis fini, la fermeture ne commence que si la Ready Room a ete entendue : le dernier GET repondu (200, ses ordres traites, ou 204) a 40 s au plus, et
il est de ce passage. Sinon l'ordre attend, toujours annulable, dans le canal : 60 s au plus apres la fin du preavis ou l'ouverture du canal, la plus tardive ;
le canal fini avant, un seul relais pour la meme attente. Rien : l'ordre tombe, la machine reste allumee. 401, 403, 404 : il tombe aussitot.

Le deroule : le preavis (le hook le dit aux joueurs par commande\machine.txt ; annulable jusqu'ici), la fermeture de chaque DCS par son hook (a defaut son
processus est termine, et lui seul), une passe d'envoi des .rrlog bornee, puis l'arret de Windows avec 30 s de delai. Apres le resultat " fait ", plus aucun
appel a la Ready Room.

L'ordre vit dans readyroom_envoi.arret, a cote du script : un preavis peut durer plus qu'un passage. Une ligne : RRARRET, 1, identifiant, etape (preavis,
fermeture, envoi, demande), fin du preavis, texte, compteur monotone, instant de demarrage de Windows (s), dernier signe de vie, preavis_s, instant et compteur
de reception, relais (0 ; 1 : preavis a suivre ; 2 : attente de la Ready Room a suivre), dossiers des instances vues a la prise (separes par " | "), fin. Un ordre ne passe d'un passage au suivant que par un relais explicite : ecrit par un passage qui finit de lui-meme pendant le
preavis, efface des que le suivant reprend l'ordre. Il ne passe jamais un demarrage de Windows. Dans le doute, on n'eteint pas.

Windows PowerShell 5.1 et PowerShell 7, sans module. ASCII pur (5.1 lit un fichier sans BOM dans la page de code du systeme).
L'appelant fournit les fonctions de readyroom_envoi.ps1 (Write-Journal, Get-ErreurInterne, Get-ConfigurationEnvoi, Get-RacineSavedGames, Invoke-Passe) et de
readyroom_maj.ps1 (Get-InstancesAvecAgent, Test-EtatLien). Tout ce qui suit la reception d'un ordre se sert aussi de readyroom_pilotage.ps1, de
readyroom_etat.ps1 et de readyroom_ordres.ps1, charges avec le pilotage.
#>

# ------------------------------------------------------------------ les constantes
$script:ArretPriseS = 120            # un ordre tenu depuis plus de 2 min : " trop tard : redemander "
$script:ArretBootS = 10              # l'instant de demarrage de Windows decale de plus : un autre demarrage
$script:ArretSigneS = 180            # un preavis dont le dernier signe de vie est plus vieux tombe
$script:ArretSigneEcritS = 5         # le signe de vie se reecrit toutes les 5 s
$script:ArretTourS = 30              # plus entre deux tours du suivi (machine suspendue) : l'ordre tombe
$script:ArretDemandeS = 600          # apres l'arret demande, le silence ; au-dela, la vie normale reprend
$script:ArretFermetureS = 60         # un DCS pas ferme : son processus est termine
$script:ArretLibereS = 5             # apres la fin d'un processus, l'attente que dcs.log soit libre
$script:ArretVieS = 30               # un hook qui n'a rien ecrit depuis plus est muet
$script:ArretEnvoiS = 150            # la passe d'envoi : borne_extinction_s, 150 s au plus
$script:ArretAgeS = 600              # juste avant l'arret : l'ordre a au plus preavis_s + 600 s
$script:ArretFaitS = 20              # le resultat " fait " : nouvel essai sans reponse, 20 s en tout
$script:ArretDelaiS = 10             # pendant le preavis, aucun appel ne peut bloquer un tour plus longtemps
$script:ArretPreavisMaxS = 300
$script:ArretTexteMax = 200
$script:ArretEntenduS = 40           # le preavis ne finit que si le dernier GET repondu, dans ce passage, a 40 s au plus
$script:ArretAttenteS = 60           # sinon un GET repondu est attendu, 60 s au plus apres la fin du preavis ou l'ouverture du canal
$script:ArretArreteeS = 300          # une mission arretee depuis plus : 0 joueur ; avant, le compte est illisible (changement de mission)
$script:ArretNoyau = New-Object System.Version(1, 14, 0)          # le premier noyau qui lit machine.txt

$script:Arret = $null                # l'ordre en cours
$script:ArretCfg = $null
$script:ArretPaquet = ''
$script:ArretConfig = ''
$script:ArretPret = $false           # le preavis est fini : le canal se ferme, la fermeture commence
$script:ArretEntenduC = $null        # le compteur au dernier GET repondu de ce passage
$script:ArretCanalC = $null          # le compteur a l'ouverture du canal de ce passage
$script:ArretAttenteC = $null        # le compteur au debut de l'attente d'un GET repondu (preavis fini)
$script:ArretAttenteRelayee = $false # cette attente a deja passe un relais : pas de second
$script:ArretSuivi = $null           # l'instant (horloge et compteur) du dernier tour
$script:ArretEnTour = $false
$script:ArretDit = @{}
$script:ArretUtf8 = New-Object System.Text.UTF8Encoding($false)

function Write-ArretLog {
    param([string]$Texte)
    Write-Journal 'machine' $Texte
}

function Write-ArretErreur {
    param($Ex)
    $t = (Get-ErreurInterne -Ex $Ex).GetType().Name
    if ($script:ArretDit.ContainsKey($t)) { return }
    $script:ArretDit[$t] = $true
    Write-ArretLog ('erreur : ' + $t)
}

function Get-ArretTexte {
    param([string]$Cle)
    # les details rendus a la Ready Room (le fichier est en ASCII)
    $e = [string][char]0xE9
    $a = [string][char]0xE0
    $ec = [string][char]0xEA
    switch ($Cle) {
        'refuse-serveur' { return ('refus' + $e + ' sur le serveur') }
        'tard' { return 'trop tard : redemander' }
        'droit' { return ('droit d''' + $e + 'teindre absent') }
        'joueurs' { return ('des joueurs sont connect' + $e + 's') }
        'pret' { return ('pas pr' + $ec + 't : attend la prochaine mission') }
        'rien' { return ('rien ' + $a + ' annuler') }
        'annule' { return ('annul' + $e) }
        'preavis' { return ('pr' + $e + 'avis') }
        'fermeture' { return 'fermeture de DCS' }
        'envoi' { return 'envoi des .rrlog' }
        'fait' { return ('arr' + $ec + 't de Windows demand' + $e) }
        'windows' { return ('arr' + $ec + 't refus' + $e + ' par Windows') }
    }
    return $Cle
}

# ------------------------------------------------------------------ Windows : ce que le banc double
function Test-ArretWindows {
    return ([System.IO.Path]::DirectorySeparatorChar -eq '\')
}

function Get-ArretHorloge {
    # l'horloge et le compteur monotone depuis le demarrage de Windows, en secondes
    return [pscustomobject]@{ Utc = [DateTime]::UtcNow; Compteur = ([double][System.Diagnostics.Stopwatch]::GetTimestamp() / [double][System.Diagnostics.Stopwatch]::Frequency) }
}

function Invoke-ArretWhoami {
    $ErrorActionPreference = 'Continue'
    $exe = [System.IO.Path]::Combine($env:SystemRoot, 'System32', 'whoami.exe')
    return (@(& $exe /priv 2>$null) -join "`n")
}

function Get-ArretProcessus {
    # les DCS en marche : { Id ; Ligne (la ligne de commande, $null si on n'y a pas droit) }
    foreach ($p in @(Get-CimInstance -ClassName Win32_Process -Filter "Name = 'DCS.exe' OR Name = 'DCS_server.exe'" -OperationTimeoutSec 10 -ErrorAction Stop)) {
        [pscustomobject]@{ Id = [int]$p.ProcessId; Ligne = $p.CommandLine }
    }
}

function Stop-ArretProcessus {
    param([int]$Id)
    # le numero est revu juste avant : ce n'est toujours un DCS
    $p = Get-Process -Id $Id -ErrorAction Stop
    if (@('DCS', 'DCS_server') -notcontains $p.ProcessName) { return $false }
    $p.Kill()
    return $true
}

function Invoke-ArretExtinction {
    # LE seul endroit qui arrete la machine : arret complet, 30 s de delai, les autres programmes se ferment sans enregistrer. Rend le code de sortie.
    $ErrorActionPreference = 'Continue'
    $exe = [System.IO.Path]::Combine($env:SystemRoot, 'System32', 'shutdown.exe')
    $global:LASTEXITCODE = -1
    $null = & $exe /s /t 30 /d 'p:0:0' 2>&1
    return [int]$global:LASTEXITCODE
}

function Test-ArretDroit {
    # SeShutdownPrivilege parmi les privileges du compte, active ou non ; illisible vaut absent
    try { return ((Invoke-ArretWhoami) -cmatch '\bSeShutdownPrivilege\b') }
    catch { return $false }
}

# ------------------------------------------------------------------ le fichier de l'ordre
function Get-ArretChemin {
    return [System.IO.Path]::Combine($PSScriptRoot, 'readyroom_envoi.arret')
}

function ConvertTo-ArretNombre {
    param([double]$N)
    return $N.ToString('0.000', [System.Globalization.CultureInfo]::InvariantCulture)
}

function Format-ArretDate {
    param([DateTime]$Date)
    return $Date.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
}

function Get-ArretBoot {
    param($Horloge)
    return (($Horloge.Utc.Ticks / 10000000.0) - $Horloge.Compteur)
}

function Read-ArretFichier {
    # l'ordre note ; $null sans fichier ; Etape vide si le fichier est illisible ou d'une autre forme
    $f = Get-ArretChemin
    if (-not [System.IO.File]::Exists($f)) { return $null }
    $mauvais = [pscustomobject]@{ Id = ''; Etape = '' }
    try {
        $c = ([System.IO.File]::ReadAllText($f, $script:ArretUtf8)).TrimEnd([char[]]@("`r", "`n")).Split([char]9)
        if (($c.Length -ne 15) -or ($c[0] -cne 'RRARRET') -or ($c[1] -cne '1') -or ($c[14] -cne 'fin')) { return $mauvais }
        if (($c[2] -notmatch '\A[A-Za-z0-9-]{1,64}\z') -or (@('preavis', 'fermeture', 'envoi', 'demande') -cnotcontains $c[3])) { return $mauvais }
        $inv = [System.Globalization.CultureInfo]::InvariantCulture
        $style = [System.Globalization.DateTimeStyles]([System.Globalization.DateTimeStyles]::AssumeUniversal -bor [System.Globalization.DateTimeStyles]::AdjustToUniversal)
        $forme = "yyyy-MM-dd'T'HH:mm:ss'Z'"
        return [pscustomobject]@{
            Id = $c[2]; Etape = $c[3]; Fin = [DateTime]::ParseExact($c[4], $forme, $inv, $style); Texte = $c[5]
            Compteur = [double]::Parse($c[6], $inv); Boot = [double]::Parse($c[7], $inv); Signe = [DateTime]::ParseExact($c[8], $forme, $inv, $style)
            PreavisS = [int]::Parse($c[9], $inv); Recu = [DateTime]::ParseExact($c[10], $forme, $inv, $style); RecuC = [double]::Parse($c[11], $inv); Relais = $c[12]; Instances = @($c[13].Split('|') | Where-Object { $_.Length -gt 0 })
        }
    }
    catch { return $mauvais }
}

function Write-ArretFichier {
    # l'ordre en cours, avec son signe de vie ; s'ecrit AVANT chaque etape. Leve si ce n'est pas possible.
    $a = $script:Arret
    $h = Get-ArretHorloge
    $l = (@('RRARRET', '1', $a.Id, $a.Etape, (Format-ArretDate $a.Fin), $a.Texte, (ConvertTo-ArretNombre $h.Compteur), (ConvertTo-ArretNombre (Get-ArretBoot $h)),
            (Format-ArretDate $h.Utc), [string]$a.PreavisS, (Format-ArretDate $a.Recu), (ConvertTo-ArretNombre $a.RecuC), $a.Relais, (@($a.Instances) -join '|'), 'fin') -join "`t") + "`n"
    Write-PilSur -Dossier $PSScriptRoot -Nom 'readyroom_envoi.arret' -Texte $l
    $a.Signe = $h.Utc
}

function Get-ArretInstances {
    param($Cfg)
    # les instances ou l'agent est installe ; leve si la lecture echoue : un echec n'est jamais une liste vide
    return @(Get-InstancesAvecAgent -Racine (Get-RacineSavedGames -Cfg $Cfg) -DossierEnregistrements $Cfg.Dossier -Strict)
}

function Get-ArretToutes {
    # { Lue (faux : la lecture a echoue) ; Lues ; Absentes : vues a la prise de l'ordre et plus lues }
    $lues = @()
    $lue = $true
    try { $lues = @(Get-ArretInstances -Cfg $script:ArretCfg) }
    catch {
        $lue = $false
        Write-ArretErreur $_.Exception
    }
    $absentes = @()
    if ($null -ne $script:Arret) {
        foreach ($p in @($script:Arret.Instances)) {
            if (@($lues | Where-Object { $_.Chemin -ieq $p }).Count -eq 0) { $absentes += , [pscustomobject]@{ Nom = [System.IO.Path]::GetFileName($p); Chemin = $p } }
        }
    }
    return [pscustomobject]@{ Lue = $lue; Lues = @($lues); Absentes = @($absentes) }
}

function Get-ArretCommande {
    param([string]$Instance)
    # le dossier commande de l'instance, ou '' s'il manque ou passe par un lien ou une jonction
    $p = $Instance
    if (Test-EtatLien -Chemin $p) { return '' }
    foreach ($s in 'Logs', 'ReadyRoom', 'commande') {
        $p = [System.IO.Path]::Combine($p, $s)
        if (Test-EtatLien -Chemin $p) { return '' }
    }
    if (-not [System.IO.Directory]::Exists($p)) { return '' }
    return $p
}

function Remove-ArretMachine {
    param([string]$Instance)
    $d = Get-ArretCommande -Instance $Instance
    if ($d.Length -eq 0) { return }
    foreach ($nom in 'machine.txt', 'machine.txt.tmp', 'machine.vu') { try { [System.IO.File]::Delete([System.IO.Path]::Combine($d, $nom)) } catch { } }
}

function Remove-ArretFichiers {
    param($Cfg, $Connues = @())
    # l'ordre note et le machine.txt de chaque instance, lue ou connue de l'ordre
    foreach ($f in (Get-ArretChemin), ((Get-ArretChemin) + '.tmp')) { try { [System.IO.File]::Delete($f) } catch { Write-ArretErreur $_.Exception } }
    $chemins = @($Connues)
    try { foreach ($i in @(Get-ArretInstances -Cfg $Cfg)) { $chemins += $i.Chemin } }
    catch { Write-ArretErreur $_.Exception }
    foreach ($p in $chemins) { if (-not [string]::IsNullOrEmpty($p)) { Remove-ArretMachine -Instance $p } }
}

# ------------------------------------------------------------------ au depart d'un passage, tous modes : un ordre ne passe jamais un demarrage de Windows
function Test-ArretGarde {
    param($Ordre, $Horloge)
    # '' : l'ordre note est garde ; sinon pourquoi il est efface, sans etre joue ni rendu
    if ($Ordre.Etape.Length -eq 0) { return 'fichier hors forme' }
    if (($Horloge.Compteur -lt $Ordre.Compteur) -or ([Math]::Abs((Get-ArretBoot $Horloge) - $Ordre.Boot) -gt $script:ArretBootS)) { return 'Windows a redemarre' }
    $age = [Math]::Max(($Horloge.Utc - $Ordre.Signe).TotalSeconds, $Horloge.Compteur - $Ordre.Compteur)
    if ($Ordre.Etape -ceq 'preavis') {
        if (@('1', '2') -cnotcontains $Ordre.Relais) { return 'passage interrompu' }
        if ($age -gt $script:ArretSigneS) { return 'signe de vie trop vieux' }
        return ''
    }
    if ($Ordre.Etape -ceq 'demande') {
        if ($age -ge $script:ArretDemandeS) { return 'Windows tourne encore' }
        return ''
    }
    return 'passage interrompu'
}

function Invoke-ArretDepart {
    param($Cfg)
    # rend '' (pas d'ordre), 'preavis' (a reprendre) ou 'demande' (arret demande : ce passage n'appelle rien)
    try {
        $a = Read-ArretFichier
        if ($null -eq $a) { return '' }
        $raison = Test-ArretGarde -Ordre $a -Horloge (Get-ArretHorloge)
        if ($raison.Length -gt 0) {
            $connues = @()
            if ($null -ne $a.PSObject.Properties['Instances']) { $connues = @($a.Instances) }
            Remove-ArretFichiers -Cfg $Cfg -Connues $connues
            Write-ArretLog (('ordre ' + $a.Id).TrimEnd() + ' : efface sans etre joue (' + $raison + ')')
            return ''
        }
        if ($a.Etape -ceq 'preavis') {
            # le relais se remet a 0 des l'ordre garde : un passage coupe avant la reprise n'en laisse pas
            $script:ArretAttenteRelayee = ($a.Relais -ceq '2')
            $a.Relais = '0'
            Reset-ArretRelais
        }
        $script:Arret = $a
        return $a.Etape
    }
    catch {
        Write-ArretErreur $_.Exception
        try { Remove-ArretFichiers -Cfg $Cfg } catch { }
        return ''
    }
}

function Reset-ArretRelais {
    # le champ relais de la note remis a 0, le reste intact (le module du pilotage n'est pas encore charge) ; leve si ce n'est pas possible
    $f = Get-ArretChemin
    $c = ([System.IO.File]::ReadAllText($f, $script:ArretUtf8)).TrimEnd([char[]]@("`r", "`n")).Split([char]9)
    $c[12] = '0'
    [System.IO.File]::WriteAllText($f + '.tmp', (($c -join "`t") + "`n"), $script:ArretUtf8)
    [System.IO.File]::Replace($f + '.tmp', $f, [NullString]::Value)
}

function Set-ArretContexte {
    param($Cfg, [string]$Paquet, [string]$Config)
    $script:ArretCfg = $Cfg
    $script:ArretPaquet = $Paquet
    $script:ArretConfig = $Config
}

function Set-ArretCrochets {
    # pose apres chaque chargement de readyroom_ordres.ps1, qui remet ses variables
    $script:OrdresArretOrdre = $null
    if (Test-ArretWindows) { $script:OrdresArretOrdre = { param($x, $id, $type, $recu) Invoke-ArretOrdre -X $x -Id $id -Type $type -RecuS $recu } }
    $script:OrdresArretOccupe = { $null -ne $script:Arret }
    $script:OrdresArretConnu = { param($id) ($null -ne $script:Arret) -and ($script:Arret.Id -ceq $id) }
    $script:OrdresArretPret = $script:ArretPret
    # un GET repondu il y a $age secondes ; la Ready Room qui refuse le canal (401, 403, 404) pendant le preavis fait tomber l'ordre
    $script:OrdresEntendu = { param($age) $script:ArretEntenduC = (Get-ArretHorloge).Compteur - $age }
    $script:OrdresRefus = {
        if (($null -ne $script:Arret) -and ($script:Arret.Etape -ceq 'preavis') -and (-not $script:ArretPret)) { Stop-Arret 'canal refuse par la Ready Room, Windows reste allume' }
    }
    $script:PilArretEnCours = ($null -ne $script:Arret)
    $preavis = (($null -ne $script:Arret) -and (-not $script:ArretPret))
    $script:OrdresDelaiMaxS = 0
    $script:OrdresApres = $null
    if ($preavis) {
        $script:OrdresDelaiMaxS = $script:ArretDelaiS
        $script:OrdresApres = { Invoke-ArretTour -Garde }          # la reponse d'un GET n'est pas encore traitee : le preavis ne finit pas ici
    }
}

function Invoke-ArretReprise {
    # le passage suivant reprend le preavis : le relais est retire aussitot
    if (($null -eq $script:Arret) -or ($script:Arret.Etape -cne 'preavis')) { return }
    try {
        $script:Arret.Relais = '0'
        Write-ArretFichier
        $script:ArretSuivi = $null
        Set-ArretCrochets
        Write-ArretLog ('ordre ' + $script:Arret.Id + ' : preavis repris')
        Invoke-ArretTour
    }
    catch {
        Write-ArretErreur $_.Exception
        Stop-Arret 'reprise impossible'
    }
}

function Start-ArretRetenue {
    # le canal s'ouvre : l'attente d'un GET repondu ne se compte pas d'avant
    if ($null -eq $script:ArretCanalC) { $script:ArretCanalC = (Get-ArretHorloge).Compteur }
}

# ------------------------------------------------------------------ les envois
function Send-ArretStatut {
    param([string]$Id, [string]$Statut, [string]$Detail, [double]$BorneS = 0)
    # un POST sur la route des resultats ; $BorneS > 0 : nouvel essai tant qu'il n'y a pas de reponse, dans cette borne
    try {
        $base = Get-OrdresAdresse -AdresseRrlog $script:ArretCfg.Adresse
        if ($null -eq $base) { return }
        $version = Get-OrdresVersion -Paquet $script:ArretPaquet
        $json = '{"statut":"' + $Statut + '","detail":"' + (ConvertTo-OrdresJsonTexte -Texte $Detail) + '","version":"' + (ConvertTo-OrdresJsonTexte -Texte $version) + '"}'
        $chrono = [System.Diagnostics.Stopwatch]::StartNew()
        while ($true) {
            $delai = [double]$script:ArretDelaiS
            if ($BorneS -gt 0) { $delai = [Math]::Min($delai, $BorneS - $chrono.Elapsed.TotalSeconds) }
            $appels = $script:OrdresAppels
            $r = Invoke-OrdresRequete -Methode 'POST' -Adresse ($base + '/' + $Id) -Cfg $script:ArretCfg -Version $version -Json $json -DelaiS ([Math]::Max(1.0, $delai))
            $script:OrdresAppels = $appels          # le compte du canal ne porte que les ordres
            if ($r.Code -ne 0) {
                if (($r.Code -ne 200) -and ($r.Code -ne 201) -and ($r.Code -ne 404)) { Write-ArretLog ('resultat de ' + $Id + ' : reponse ' + $r.Code) }
                return
            }
            if (($BorneS -le 0) -or (($BorneS - $chrono.Elapsed.TotalSeconds) -lt 2)) { break }
            [System.Threading.Thread]::Sleep(1000)
        }
        Write-ArretLog ('resultat de ' + $Id + ' : aucune reponse')
    }
    catch { Write-ArretErreur $_.Exception }
}

# ------------------------------------------------------------------ les joueurs, les cases
function Get-ArretComptes {
    # par instance : Tourne (DCS en marche) ; Joueurs ($null : compte illisible)
    param($Toutes)
    foreach ($i in @($Toutes.Lues)) {
        $tourne = $true
        $joueurs = $null
        try {
            $logs = [System.IO.Path]::Combine($i.Chemin, 'Logs')
            $ligne = Read-EtatFichier -Chemin ([System.IO.Path]::Combine($logs, 'ReadyRoom', 'etat', 'etat.txt'))
            $verrou = Get-EtatVerrou -Chemin ([System.IO.Path]::Combine($logs, 'dcs.log'))
            $e = Get-EtatInstance -Ligne $ligne -Verrou $verrou -DernierLog $null -Maintenant ([DateTime]::UtcNow)
            $tourne = ($e.Etat -cne 'dcs-arrete')
            if (($e.Etat -ceq 'en-cours') -or ($e.Etat -ceq 'en-pause')) { $joueurs = $e.Joueurs }
            elseif ($e.Etat -ceq 'mission-arretee') {
                # un changement de mission passe par cet etat, joueurs connectes : 0 seulement s'il dure
                $d = ConvertTo-EtatDate -Texte ([string]$e.Depuis)
                if (($null -ne $d) -and (([DateTime]::UtcNow - $d).TotalSeconds -gt $script:ArretArreteeS)) { $joueurs = 0 }
            }
        }
        catch { Write-ArretErreur $_.Exception }
        [pscustomobject]@{ Nom = $i.Nom; Chemin = $i.Chemin; Tourne = $tourne; Joueurs = $joueurs }
    }
    # une instance vue a la prise et plus lue, ou une lecture en echec sans rien de connu : compte illisible
    foreach ($i in @($Toutes.Absentes)) { [pscustomobject]@{ Nom = $i.Nom; Chemin = $i.Chemin; Tourne = $true; Joueurs = $null } }
    if ((-not $Toutes.Lue) -and (@($Toutes.Absentes).Count -eq 0)) { [pscustomobject]@{ Nom = ''; Chemin = ''; Tourne = $true; Joueurs = $null } }
}

function Test-ArretVide {
    param($Comptes)
    # aucun DCS en marche, ou chacun avec un compte lisible de 0 : un compte illisible n'est jamais compte vide
    foreach ($c in @($Comptes)) { if ($c.Tourne -and (($null -eq $c.Joueurs) -or ($c.Joueurs -gt 0))) { return $false } }
    return $true
}

function Test-ArretCases {
    # les deux cases, relues ; une configuration illisible vaut decochee
    try { return (([bool](Get-ConfigurationEnvoi -Chemin $script:ArretConfig).ArretMachine) -and (Test-ArretWindows)) }
    catch { return $false }
}

# ------------------------------------------------------------------ la fin d'un ordre
function Stop-Arret {
    param([string]$Raison = '')
    # l'ordre tombe : efface, avec les machine.txt. $Raison non vide : une ligne au journal.
    $id = ''
    $connues = @()
    if ($null -ne $script:Arret) {
        $id = $script:Arret.Id
        $connues = @($script:Arret.Instances)
    }
    $script:Arret = $null
    $script:ArretPret = $false
    $script:ArretAttenteC = $null
    $script:ArretAttenteRelayee = $false
    Set-ArretCrochets
    Remove-ArretFichiers -Cfg $script:ArretCfg -Connues $connues
    if ($Raison.Length -gt 0) { Write-ArretLog ('ordre ' + $id + ' : abandonne (' + $Raison + ')') }
}

# ------------------------------------------------------------------ le preavis : un tour par seconde, a cote du canal
function Invoke-ArretTour {
    param([switch]$Garde)          # apres une requete : les controles et le signe de vie, jamais la fin du preavis
    if ($script:ArretEnTour -or ($null -eq $script:Arret) -or ($script:Arret.Etape -cne 'preavis') -or $script:ArretPret) { return }
    $script:ArretEnTour = $true
    try {
        $h = Get-ArretHorloge
        $avant = $script:ArretSuivi
        if (($null -ne $avant) -and ((($h.Utc - $avant.Utc).TotalSeconds -gt $script:ArretTourS) -or (($h.Compteur - $avant.Compteur) -gt $script:ArretTourS))) {
            Stop-Arret 'passage suspendu'
            return
        }
        $script:ArretSuivi = $h
        if (-not (Test-ArretCases)) {
            $id = $script:Arret.Id
            $script:ArretCfg.ArretMachine = $false
            Stop-Arret 'case decochee'
            Send-ArretStatut -Id $id -Statut 'refuse' -Detail (Get-ArretTexte 'refuse-serveur') -BorneS $script:ArretFaitS
            return
        }
        if (-not $Garde) {
            if (($h.Utc -ge $script:Arret.Fin) -or (Test-ArretVide -Comptes @(Get-ArretComptes -Toutes (Get-ArretToutes)))) {
                # le preavis est fini : la suite seulement si la Ready Room vient d'etre entendue (une annulation a pu etre donnee)
                if (($null -ne $script:ArretEntenduC) -and (($h.Compteur - $script:ArretEntenduC) -le $script:ArretEntenduS)) {
                    $script:ArretPret = $true
                    Set-ArretCrochets
                    return
                }
                if ($null -ne $script:ArretCanalC) {
                    if ($null -eq $script:ArretAttenteC) { $script:ArretAttenteC = $h.Compteur }
                    elseif (($h.Compteur - $script:ArretAttenteC) -ge $script:ArretAttenteS) {
                        Stop-Arret 'Ready Room non entendue, Windows reste allume'
                        return
                    }
                }
            }
            else { $script:ArretAttenteC = $null }
        }
        if (($h.Utc - $script:Arret.Signe).TotalSeconds -ge $script:ArretSigneEcritS) { Write-ArretFichier }
    }
    catch { Write-ArretErreur $_.Exception }
    finally { $script:ArretEnTour = $false }
}

# ------------------------------------------------------------------ un ordre recu
function Get-ArretValeur {
    param($X, [string]$Nom)
    $p = $X.PSObject.Properties[$Nom]
    if ($null -eq $p) { return $null }
    return $p.Value
}

function Test-ArretNombre {
    param($V)
    return (($V -is [int]) -or ($V -is [long]) -or ($V -is [double]) -or ($V -is [decimal]))
}

function New-ArretResultat {
    param([string]$Statut, [string]$Detail)
    return [pscustomobject]@{ Statut = $Statut; Detail = $Detail; Installee = $false }
}

function Invoke-ArretOrdre {
    param($X, [string]$Id, [string]$Type, [double]$RecuS)
    # rend $null (pris, ou deja en cours), ou { Statut ; Detail } a rendre tout de suite
    if (($null -ne $script:Arret) -and ($script:Arret.Id -ceq $Id)) { return $null }
    if (-not (Test-ArretCases)) { return (New-ArretResultat 'refuse' (Get-ArretTexte 'refuse-serveur')) }

    if ($Type -ceq 'machine-annuler') {
        $cible = Get-ArretValeur $X 'annule'
        if (($null -eq $script:Arret) -or ($script:Arret.Etape -cne 'preavis') -or $script:ArretPret -or ($cible -isnot [string]) -or ($script:Arret.Id -cne $cible)) {
            return (New-ArretResultat 'refuse' (Get-ArretTexte 'rien'))
        }
        Stop-Arret 'annule'
        Send-ArretStatut -Id $cible -Statut 'refuse' -Detail (Get-ArretTexte 'annule') -BorneS $script:ArretFaitS
        return (New-ArretResultat 'fait' (Get-ArretTexte 'annule'))
    }
    if ($Type -cne 'machine-arreter') { return (New-ArretResultat 'refuse' 'ordre inconnu de cette version') }

    # dans cet ordre, sans toucher a rien : le delai, le droit, les joueurs que l'ecran n'avait pas vus, un hook qui ne saurait pas prevenir
    if ((($script:Debut.Elapsed.TotalSeconds - $RecuS) -gt $script:ArretPriseS) -or ($null -ne $script:Arret)) { return (New-ArretResultat 'refuse' (Get-ArretTexte 'tard')) }
    if (-not (Test-ArretDroit)) { return (New-ArretResultat 'refuse' (Get-ArretTexte 'droit')) }
    $preavis = 60          # le defaut du contrat, pour une valeur qui n'est pas un nombre
    $v = Get-ArretValeur $X 'preavis_s'
    if ($null -eq $v) { $preavis = 0 }
    elseif (Test-ArretNombre $v) { $preavis = [int][Math]::Max(0, [Math]::Min($script:ArretPreavisMaxS, [double]$v)) }
    $lues = @(Get-ArretInstances -Cfg $script:ArretCfg)          # une lecture en echec leve : le canal rend " echec ", rien n'est touche
    $comptes = @(Get-ArretComptes -Toutes ([pscustomobject]@{ Lue = $true; Lues = $lues; Absentes = @() }))
    $habites = @($comptes | Where-Object { ($null -ne $_.Joueurs) -and ($_.Joueurs -gt 0) })
    $vus = Get-ArretValeur $X 'joueurs_vus'
    if ((Test-ArretNombre $vus) -and ([double]$vus -eq 0) -and ($preavis -eq 0) -and ($habites.Count -gt 0)) { return (New-ArretResultat 'refuse' (Get-ArretTexte 'joueurs')) }
    if ($preavis -gt 0) {
        foreach ($c in $habites) {
            $d = Get-ArretCommande -Instance $c.Chemin
            if ($d.Length -eq 0) { continue }
            $vie = Read-PilLigne -Dossier $d -Nom 'vie.txt' -Tag 'RRVIE' -N 5
            if (($null -eq $vie) -or ((Get-PilAge -Instant $vie[2] -Maintenant ([DateTime]::UtcNow)) -gt $script:ArretVieS)) { continue }
            $version = $null
            try { $version = New-Object System.Version($vie[3]) } catch { }
            if (($null -ne $version) -and ($version -lt $script:ArretNoyau)) { return (New-ArretResultat 'refuse' (Get-ArretTexte 'pret')) }
        }
    }

    # l'ordre est pris
    $h = Get-ArretHorloge
    $texte = ConvertTo-PilChaine (Get-ArretValeur $X 'preavis_texte') $script:ArretTexteMax
    $script:Arret = [pscustomobject]@{ Id = $Id; Etape = 'preavis'; Fin = $h.Utc.AddSeconds($preavis); Texte = $texte; Compteur = $h.Compteur; Boot = (Get-ArretBoot $h); Signe = $h.Utc; PreavisS = $preavis; Recu = $h.Utc; RecuC = $h.Compteur; Relais = '0'; Instances = @($lues | ForEach-Object { $_.Chemin }) }
    try { Write-ArretFichier }
    catch {
        $ex = $_
        Stop-Arret 'ordre non note'
        throw $ex          # le canal rend " echec "
    }
    Write-ArretLog ('ordre ' + $Id + ' : pris, preavis ' + $preavis + ' s')
    Stop-DepTransfert          # rien d'autre ne tourne pendant l'arret
    $script:ArretSuivi = $h
    $script:ArretAttenteC = $null
    $script:ArretAttenteRelayee = $false
    $script:ArretPret = (($preavis -eq 0) -or (Test-ArretVide -Comptes $comptes))
    Set-ArretCrochets
    if (-not $script:ArretPret) {
        Write-ArretMachine -Etape 'preavis' -Fin $script:Arret.Fin -Texte $texte -Instances $comptes
        Send-ArretStatut -Id $Id -Statut 'en-cours' -Detail (Get-ArretTexte 'preavis')
    }
    return $null
}

function Write-ArretMachine {
    param([string]$Etape, [DateTime]$Fin, [string]$Texte, $Instances)
    # commande\machine.txt, ce que le hook lit
    $l = (@('RRMACHINE', '1', $Etape, (Format-ArretDate ([DateTime]::UtcNow)), (Format-ArretDate $Fin), $Texte, 'fin') -join "`t") + "`n"
    foreach ($i in @($Instances)) {
        $d = Get-ArretCommande -Instance $i.Chemin
        if ($d.Length -eq 0) { continue }
        try { Write-PilSur -Dossier $d -Nom 'machine.txt' -Texte $l }
        catch { Write-ArretErreur $_.Exception }
    }
}

# ------------------------------------------------------------------ la fermeture de DCS
function Test-ArretTenu {
    param([string]$Instance)
    return ((Get-EtatVerrou -Chemin ([System.IO.Path]::Combine($Instance, 'Logs', 'dcs.log'))) -ceq 'tenu')
}

function Get-ArretNomW {
    param($Ligne)
    # le nom donne par -w sur une ligne de commande ; '' sans -w
    $m = [regex]::Match([string]$Ligne, '(?:\A|\s)"?-w"?\s+(?:"(?<nom>[^"]*)"|(?<nom>[^\s"]+))')
    if ($m.Success) { return $m.Groups['nom'].Value }
    return ''
}

function Find-ArretProcessus {
    param($Instance, $Instances)
    # le numero du processus de cette instance, ou 0 : dans le doute, aucun processus n'est termine
    $procs = @(Get-ArretProcessus)
    $siens = @($procs | Where-Object { ($null -ne $_.Ligne) -and ((Get-ArretNomW $_.Ligne) -ieq $Instance.Nom) })
    if ($siens.Count -eq 1) { return $siens[0].Id }
    if ($siens.Count -gt 1) { return 0 }
    # un seul processus sans -w, et une seule instance vivante qu'aucun -w ne reconnait
    if (@($procs | Where-Object { [string]::IsNullOrEmpty($_.Ligne) }).Count -gt 0) { return 0 }
    $sans = @()
    $noms = @()
    foreach ($p in $procs) {
        $n = Get-ArretNomW $p.Ligne
        if ($n.Length -eq 0) { $sans += , $p; continue }
        if (@($Instances | Where-Object { $_.Nom -ieq $n }).Count -eq 0) { return 0 }          # un -w qu'on ne reconnait pas : on ne sait plus qui est qui
        $noms += $n
    }
    if ($sans.Count -ne 1) { return 0 }
    $inconnues = @($Instances | Where-Object { (Test-ArretTenu -Instance $_.Chemin) -and ($noms -inotcontains $_.Nom) })
    if (($inconnues.Count -ne 1) -or ($inconnues[0].Nom -ine $Instance.Nom)) { return 0 }
    return $sans[0].Id
}

function Stop-ArretDcs {
    param($Instance, $Instances)
    # termine le processus de l'instance ; rend 1 s'il l'est
    try {
        $id = Find-ArretProcessus -Instance $Instance -Instances $Instances
        if (($id -gt 0) -and (Stop-ArretProcessus -Id $id)) { return 1 }
    }
    catch { Write-ArretErreur $_.Exception }
    return 0
}

function Invoke-ArretFermeture {
    # chaque DCS en marche se ferme par son hook ; muet, ou pas ferme en 60 s : son processus. Un DCS vu ferme, ou dont le processus est termine, n'est plus
    # regarde et perd son machine.txt aussitot : relance, il ne se referme pas. Rend le nombre de processus termines.
    $toutes = Get-ArretToutes
    $instances = @(@($toutes.Lues) + @($toutes.Absentes))
    $ouvertes = @()
    foreach ($i in $instances) {
        if (Test-ArretTenu -Instance $i.Chemin) { $ouvertes += , $i }
        else { Remove-ArretMachine -Instance $i.Chemin }
    }
    if ($ouvertes.Count -eq 0) { return 0 }
    Write-ArretMachine -Etape 'fermer' -Fin ([DateTime]::UtcNow) -Texte '' -Instances $ouvertes
    $finies = @()          # processus termine : il reste a attendre que dcs.log soit libre
    $restent = @()
    foreach ($i in $ouvertes) {
        $muet = $true
        $d = Get-ArretCommande -Instance $i.Chemin
        if ($d.Length -gt 0) {
            $vie = Read-PilLigne -Dossier $d -Nom 'vie.txt' -Tag 'RRVIE' -N 5
            if (($null -ne $vie) -and ((Get-PilAge -Instant $vie[2] -Maintenant ([DateTime]::UtcNow)) -le $script:ArretVieS)) { $muet = $false }
        }
        if ($muet -and ((Stop-ArretDcs -Instance $i -Instances $instances) -eq 1)) {
            Remove-ArretMachine -Instance $i.Chemin
            $finies += , $i
        }
        else { $restent += , $i }
    }
    $chrono = [System.Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        $encore = @()
        foreach ($i in $restent) {
            if (Test-ArretTenu -Instance $i.Chemin) { $encore += , $i }
            else { Remove-ArretMachine -Instance $i.Chemin }
        }
        $restent = $encore
        if (($restent.Count -eq 0) -or ($chrono.Elapsed.TotalSeconds -ge $script:ArretFermetureS)) { break }
        [System.Threading.Thread]::Sleep(500)
    }
    foreach ($i in $restent) {
        if ((Stop-ArretDcs -Instance $i -Instances $instances) -eq 1) {
            Remove-ArretMachine -Instance $i.Chemin
            $finies += , $i
        }
    }
    $chrono.Restart()
    while (($chrono.Elapsed.TotalSeconds -lt $script:ArretLibereS) -and (@($finies | Where-Object { Test-ArretTenu -Instance $_.Chemin }).Count -gt 0)) { [System.Threading.Thread]::Sleep(500) }
    return $finies.Count
}

# ------------------------------------------------------------------ l'envoi des .rrlog
function Invoke-ArretPasse {
    # une passe aux regles du mode extinction, bornee depuis maintenant : aucun envoi ne commence au-dela, le delai de chacun est ramene au temps restant
    $fin = $script:Debut.Elapsed.TotalSeconds + [Math]::Min([double]$script:ArretCfg.BorneS, [double]$script:ArretEnvoiS)
    $cfg = $script:ArretCfg.PSObject.Copy()
    $cfg.BorneS = $fin
    $mode = $script:Mode
    $script:Mode = 'extinction'
    $script:BorneCanalReseauS = $fin
    try { Invoke-Passe -Cfg $cfg }
    catch { Write-ArretErreur $_.Exception }          # son echec n'arrete rien : le fichier partira au prochain demarrage
    finally {
        $script:Mode = $mode
        $script:BorneCanalReseauS = $null
    }
}

# ------------------------------------------------------------------ apres le preavis : plus rien n'arrete l'ordre
function Set-ArretEtape {
    param([string]$Etape)
    $script:Arret.Etape = $Etape
    Write-ArretFichier
}

function Invoke-ArretFinal {
    $id = $script:Arret.Id
    $termines = 0
    try {
        Set-ArretCrochets
        Set-ArretEtape 'fermeture'
        Write-ArretLog ('ordre ' + $id + ' : fermeture de DCS')
        Send-ArretStatut -Id $id -Statut 'en-cours' -Detail (Get-ArretTexte 'fermeture')
        $termines = Invoke-ArretFermeture
        Set-ArretEtape 'envoi'
        Write-ArretLog ('ordre ' + $id + ' : envoi des .rrlog, processus termines ' + $termines)
        Send-ArretStatut -Id $id -Statut 'en-cours' -Detail (Get-ArretTexte 'envoi')
        Invoke-ArretPasse
        # juste avant l'arret : l'ordre n'est pas vieux, a l'horloge ni au compteur
        $h = Get-ArretHorloge
        $age = [Math]::Max(($h.Utc - $script:Arret.Recu).TotalSeconds, $h.Compteur - $script:Arret.RecuC)
        if ($age -gt ($script:Arret.PreavisS + $script:ArretAgeS)) {
            Stop-Arret 'ordre trop vieux, Windows reste allume'
            return
        }
        Set-ArretEtape 'demande'          # AVANT l'appel : un passage coupe ne le redemande jamais
    }
    catch {
        Write-ArretErreur $_.Exception
        Stop-Arret 'erreur avant l arret'          # dans le doute, on n'eteint pas
        return
    }
    $code = -1
    try { $code = Invoke-ArretExtinction }
    catch { Write-ArretErreur $_.Exception }
    if ($code -eq 0) {
        Write-ArretLog ('ordre ' + $id + ' : arret de Windows demande, processus termines ' + $termines)
        Send-ArretStatut -Id $id -Statut 'fait' -Detail (Get-ArretTexte 'fait') -BorneS $script:ArretFaitS
    }
    else {
        Stop-Arret ('arret refuse par Windows, code ' + $code)
        Send-ArretStatut -Id $id -Statut 'echec' -Detail (Get-ArretTexte 'windows') -BorneS $script:ArretFaitS
    }
}

function Invoke-ArretSuite {
    # apres le canal : le preavis fini, la suite ; sinon le passage reste en vie jusqu'a l'heure de fin du canal (canal coupe compris), puis laisse le relais
    if (($null -eq $script:Arret) -or ($script:Arret.Etape -cne 'preavis')) { return }
    try {
        Start-ArretRetenue
        while (($null -ne $script:Arret) -and (-not $script:ArretPret)) {
            Invoke-ArretTour
            if (($null -eq $script:Arret) -or $script:ArretPret -or (Test-OrdresCeder) -or ($script:Debut.Elapsed.TotalSeconds -ge $script:OrdresReseauFinS)) { break }
            [System.Threading.Thread]::Sleep(1000)
        }
        if ($null -eq $script:Arret) { return }
        if ($script:ArretPret) { Invoke-ArretFinal; return }
        $relais = '1'
        if ($null -ne $script:ArretAttenteC) {
            # le canal finit pendant l'attente d'un GET repondu : un seul relais pour la meme attente
            if ($script:ArretAttenteRelayee) {
                Stop-Arret 'Ready Room non entendue, Windows reste allume'
                return
            }
            $relais = '2'
        }
        $script:Arret.Relais = $relais
        Write-ArretFichier
        Write-ArretLog ('ordre ' + $script:Arret.Id + ' : preavis a suivre au passage suivant')
    }
    catch { Write-ArretErreur $_.Exception }          # sans relais, le passage suivant efface l'ordre
}
