<#
readyroom_ordres.ps1 -- v1.14.0 -- 31 decembre 2026
Le canal d'ordres : la Ready Room peut demander a l'agent d'envoyer les enregistrements, de consulter la mise a jour, de donner sa version, d'envoyer un rapport
de diagnostic (1.10.0).
Il est charge par '.' (dot-source) par readyroom_envoi.ps1 (la tache planifiee), seulement au passage periodique, sauf si la cle "ordres" de
readyroom_envoi.json le coupe (absente = true depuis la 1.9.0), apres la passe, le calque et la mise a jour, sous le verrou du passage.
Ce fichier ne s'execute pas seul.
Depuis la 1.8.0, readyroom_etat.ps1 le charge aussi (cle "etat") pour n'avoir qu'un seul code reseau : charger n'ouvre aucun canal.

Ce qu'il fait : tant que le passage a moins de 265 s, un GET d'attente longue sur l'adresse de la configuration dont le dernier segment rrlog
devient ordres (?attente=25 ; 35 s de delai au plus, ramene au temps restant jusqu'a 285 s) ; chaque ordre recu (10 executes au plus par reponse, 30 par
passage), un a un dans l'ordre, est execute puis rendu par son POST (15 s de delai au plus, jamais apres 290 s) avant le suivant ; un ordre ecarte (au-dela
du dixieme, deja traite, canal ferme) recoit un POST "refuse" :
  rrlog          une passe d'envoi des .rrlog tout de suite (la meme que celle du passage) ; pas lance apres 200 s, aucun envoi ne commence apres 225 s
                 et le delai d'un envoi est ramene au temps restant jusqu'a 285 s ;
  agent-maj      l'appel de la version de la mise a jour tout de suite (toutes ses regles inchangees) ; pas lance apres 150 s ;
  agent-version  rien d'autre que rendre la version et l'etat de la mise a jour connu ;
  diagnostic     le rapport de readyroom_diagnostic.ps1 (charge alors seulement), envoye en texte a l'adresse dont le dernier segment rrlog devient
                 diagnostic ; pas lance apres 200 s. Depuis la 1.10.0, le meme envoi sert l'assistant (Send-OrdresDiagnostic) ;
  autre type     refuse.
Le canal se ferme a 270 s du depart du passage (aucun appel du GET ne commence apres 265 s ; rien de reseau apres 290 s), ou quand la Ready Room dit non (404, 401, 403), ou
des qu'une mise a jour vient d'etre installee.
Un ordre recu trop tard (1.11.0) n'est plus refuse : rrlog, agent-maj ou diagnostic au-dela de sa borne, et ces trois ou agent-version quand le canal se ferme
par la duree, sont gardes dans readyroom_envoi.ordres (a cote du journal : identifiant, type, instant UTC de reception ; 30 au plus) et joues a l'ouverture du
canal d'un passage suivant, avant le premier GET, chacun retire du fichier avant d'etre joue ; au-dela de 15 min : " refuse ", " trop tard : redemander ".
Un ordre de mission ne se garde jamais.
Depuis la 1.12.0, le type pause-auto (la regle de la pause automatique) suit les ordres de mission : memes conditions d'annonce, confie au meme module. Et un
ordre de mission ou pause-auto n'est plus refuse " canal ferme " : recu quand la duree a ferme le canal, il est joue comme un autre (le depot est local ; son
resultat part si un POST tient avant 290 s, sinon au passage suivant par le suivi) ; canal ferme pour une autre raison (mise a jour installee, cession), il est
refuse " trop tard : redemander ".
Depuis la 1.13.0, les types mission-deposer et mission-supprimer suivent les memes regles ; le fichier d'une mission est telecharge a part, par
readyroom_depot.ps1.
Un diagnostic en cours cede la main (1.10.0) : le signal est teste entre deux pieces du rapport, avant le filtre, avant le POST et pendant son attente ; le rapport est
alors abandonne ("echec", rapport non envoye), puis le canal se ferme.
Depuis la 1.9.0, le canal cede la main : quand le fichier de signal $script:OrdresSignal existe (pose par une passe qui attend le verrou), l'attente
d'un GET et le repli, faits par tranches d'une seconde, s'arretent, et le canal se ferme (" cede "), jamais au milieu d'un ordre : apres lui.
Le GET annonce aussi la case " Piloter le serveur " (en-tete X-RR-Agent-Pilotage-Serveur) ; cochee, depuis la 1.11.0, les types d'ordres de mission sont annonces et
ces ordres sont confies a readyroom_pilotage.ps1, qui les depose pour le hook sans bloquer le canal.
Depuis la 1.14.0, les ordres machine-arreter et machine-annuler (l'arret de la machine) sont confies a readyroom_arret.ps1 ; tant qu'un arret court,
tout autre ordre est refuse " trop tard : redemander ". Le GET annonce la case (en-tete X-RR-Agent-Arret-Machine).
Une panne ici est une ligne au journal et rien d'autre : le code de sortie du passage, les marqueurs
des .rrlog et l'etat de la mise a jour restent ceux qu'ils sont sans ce module. Le seul fichier qu'il ecrit est celui des ordres gardes ; aucun marqueur.
Ni le jeton ni un chemin ne sont jamais au journal ni dans un detail.

Windows PowerShell 5.1 et PowerShell 7, sans module. ASCII pur (5.1 lit un fichier sans BOM dans la page de code du systeme).
L'appelant fournit, pour le journal, $script:OrdresJournal (un bloc qui recoit une ligne de texte), et les fonctions de readyroom_envoi.ps1 :
Get-ErreurInterne, Invoke-Passe, Get-RacineSavedGames, et Invoke-MajSurPasse (readyroom_maj.ps1).
#>

Add-Type -AssemblyName System.Net.Http

# ------------------------------------------------------------------ les constantes
$script:OrdresFinS = 270                  # le canal s'arrete a 270 s du depart du passage ($script:Debut) : aucun ordre ne demarre apres
$script:OrdresReseauFinS = 285            # le delai d'un GET (et d'un envoi de .rrlog) est ramene au temps restant jusqu'a cet instant
$script:OrdresGetMinS = 20                # aucun GET ne commence si son delai serait de moins de 20 s : 285 - 20 = 265 s
$script:OrdresPostFinS = 290              # rien de reseau apres 290 s : le delai d'un POST est ramene au temps restant jusqu'a cet instant
$script:OrdresPostMinS = 3                # pas de POST si son delai serait de moins de 3 s
$script:OrdresRrlogMaxS = 200             # l'ordre rrlog n'est pas lance apres 200 s
$script:OrdresRrlogEnvoiS = 225           # aucun envoi de .rrlog ne commence apres 225 s quand il tourne sous un ordre
$script:OrdresMajMaxS = 150               # l'ordre agent-maj n'est pas lance apres 150 s
$script:OrdresDiagnosticMaxS = 200        # l'ordre diagnostic n'est pas lance apres 200 s
$script:OrdresDelaiDiagnosticS = 30       # le delai du POST d'un rapport de diagnostic
$script:OrdresParPassage = 30             # les ordres executes au plus par passage ; et les elements d'une reponse auxquels on repond au plus
$script:OrdresAttenteS = 25               # l'attente que la Ready Room tient (?attente=)
$script:OrdresDelaiGetS = 35              # le delai d'un GET, corps compris
$script:OrdresDelaiPostS = 15             # le delai d'un POST
$script:OrdresDelaiCedeS = 3              # le delai d'un POST "refuse" quand le signal de cession est la
$script:OrdresRepliS = 20                 # le repli : au plus un GET par 20 s quand il n'y a rien, apres une panne
$script:OrdresRapideS = 5                 # un 204 venu en moins de 5 s : la Ready Room ne tient pas l'attente
$script:OrdresMax = 10                    # les ordres executes par reponse
$script:OrdresReponseMax = 65536          # 64 Kio : le corps lu d'une reponse
$script:OrdresDetailMax = 200             # un detail : 200 caracteres au plus
$script:OrdresVersionRepli = 'RRA-V1.14.0' # la version rendue quand maj.json ne se lit pas
$script:OrdresGardeMaxS = 900             # un ordre garde plus longtemps (ou date du futur) n'est jamais joue
$script:OrdresGardeNb = 30                # les ordres gardes au plus
$script:OrdresGardeOctets = 65536         # 64 Kio : au-dela, le fichier est ignore et efface
$script:OrdresGardeTypes = 'rrlog,agent-maj,agent-version,diagnostic'          # les seuls qui se gardent : jamais un ordre de mission
$script:OrdresTypes = 'rrlog,agent-maj,agent-version,diagnostic'
$script:OrdresTypesMission = 'mission-charger,mission-relancer,mission-pause,mission-reprendre,mission-arreter,mission-annuler,pause-auto,mission-deposer,mission-supprimer'
$script:OrdresMission = $null             # pose par le script d'envoi, case " Piloter le serveur " cochee : le module du pilotage depose l'ordre
$script:OrdresMissionConnu = $null        # idem : vrai pour un ordre de mission deja depose ou rendu
$script:OrdresACote = $null               # idem : le suivi des ordres de mission, a chaque tranche d'attente, par un POST a cote du GET
$script:OrdresTypesMachine = 'machine-arreter,machine-annuler'          # l'arret de la machine (1.14.0), annonces seulement case cochee
$script:OrdresArretOrdre = $null          # pose par readyroom_arret.ps1 (Windows) : le module de l'arret prend l'ordre
$script:OrdresArretOccupe = $null         # idem : vrai tant qu'un arret court ; rien d'autre n'est alors joue
$script:OrdresArretConnu = $null          # idem : vrai pour l'ordre d'arret deja pris
$script:OrdresArretPret = $false          # idem : le preavis est fini, le canal se ferme
$script:OrdresDelaiMaxS = 0               # idem (> 0, pendant le preavis) : le delai d'un POST et du corps d'un GET ne le depasse pas
$script:OrdresApres = $null               # idem : joue apres chaque requete
$script:OrdresEntendu = $null             # idem : un GET repondu (200, ses ordres traites, ou 204) il y a $age secondes
$script:OrdresRefus = $null               # idem : la Ready Room refuse le canal (401, 403, 404)
$script:OrdresEtats = @('a-jour', 'disponible', 'installee', 'manuelle', 'echec')
$script:OrdresJournal = $null
$script:OrdresSignal = $null              # le chemin du signal de cession, pose par le script d'envoi ($null : le canal ne cede a personne)
$script:OrdresAvantGet = $null             # pose par le script d'envoi quand l'etat du serveur est transmis : avant chaque GET, rend les en-tetes a ajouter (ou $null)
$script:OrdresConfig = $null              # la configuration et le journal de ce passage, poses par le script d'envoi : le rapport de diagnostic les lit
$script:OrdresJournalChemin = $null
$script:OrdresAppels = 0
$script:OrdresTraites = 0
$script:OrdresIds = @{}                   # les identifiants executes dans ce passage
$script:OrdresUtf8 = New-Object System.Text.UTF8Encoding($false)

function Write-OrdresLog {
    param([string]$Texte)
    if ($null -ne $script:OrdresJournal) { & $script:OrdresJournal $Texte }
}

function Test-OrdresCeder {
    # une autre passe demande la main (version 1.9.0) : le fichier de signal est la ; il n'est que lu ici
    return (($null -ne $script:OrdresSignal) -and [System.IO.File]::Exists($script:OrdresSignal))
}

# ------------------------------------------------------------------ les adresses, la version, l'etat
function Get-OrdresAdresse {
    param([string]$AdresseRrlog)
    # l'adresse de la configuration dont le dernier segment " rrlog " devient " ordres " (meme hote, meme chemin) ; $null si elle n'a pas cette forme
    if (($AdresseRrlog.IndexOf('?') -ge 0) -or ($AdresseRrlog.IndexOf('#') -ge 0)) { return $null }
    $m = [regex]::Match($AdresseRrlog, '\A(.*/)rrlog/?\z')
    if (-not $m.Success) { return $null }
    return ($m.Groups[1].Value + 'ordres')
}

function Get-OrdresVersion {
    param([string]$Paquet)
    # " RRA-V1.8.0 " : la version de maj.json du paquet (la meme que celle de la mise a jour), a defaut celle de ce module
    try {
        $f = [System.IO.Path]::Combine($Paquet, 'maj.json')
        if ([System.IO.File]::Exists($f)) {
            $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($f, $script:OrdresUtf8))
            if (($null -ne $o) -and ($o -is [System.Management.Automation.PSCustomObject])) {
                $p = $o.PSObject.Properties['version']
                if (($null -ne $p) -and ($p.Value -is [string]) -and ([regex]::IsMatch([string]$p.Value, '\ARRA-V[0-9]+\.[0-9]+\.[0-9]+\z'))) { return [string]$p.Value }
            }
        }
    }
    catch { }
    return $script:OrdresVersionRepli
}

function Get-OrdresEtatMaj {
    param([string]$Paquet)
    # l'etat de la mise a jour connu (maj\etat.json, cle etat) : a-jour, disponible, installee, manuelle ou echec (une cle absente ou hors forme vaut a-jour,
    # comme pour la mise a jour elle-meme) ; " inconnu " si le fichier manque ou ne se lit pas
    try {
        $f = [System.IO.Path]::Combine($Paquet, 'maj', 'etat.json')
        if ([System.IO.File]::Exists($f)) {
            $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($f, $script:OrdresUtf8))
            if (($null -ne $o) -and ($o -is [System.Management.Automation.PSCustomObject])) {
                $p = $o.PSObject.Properties['etat']
                if (($null -ne $p) -and ($p.Value -is [string]) -and ($script:OrdresEtats -ccontains [string]$p.Value)) { return [string]$p.Value }
                return 'a-jour'
            }
        }
    }
    catch { }
    return 'inconnu'
}

function Get-OrdresDernierAppel {
    param([string]$Paquet)
    # la cle dernier_appel de maj\etat.json (la date du dernier appel de la version) ; '' si le fichier manque, ne se lit pas ou n'a pas la cle
    try {
        $f = [System.IO.Path]::Combine($Paquet, 'maj', 'etat.json')
        if ([System.IO.File]::Exists($f)) {
            $o = ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText($f, $script:OrdresUtf8))
            if (($null -ne $o) -and ($o -is [System.Management.Automation.PSCustomObject])) {
                $p = $o.PSObject.Properties['dernier_appel']
                if (($null -ne $p) -and ($p.Value -is [string])) { return [string]$p.Value }
                # PowerShell 7 rend une date ISO de ConvertFrom-Json en DateTime (5.1 la garde en texte) : la meme chaine, dans les deux cas, suffit a comparer avant et apres
                if (($null -ne $p) -and ($p.Value -is [DateTime])) { return ([DateTime]$p.Value).ToUniversalTime().ToString('o') }
            }
        }
    }
    catch { }
    return ''
}

# ------------------------------------------------------------------ les textes
function ConvertTo-OrdresMot {
    param($Valeur)
    # un mot du journal : lettres, chiffres, point, tiret et soulignement, 32 au plus ; " ? " si la valeur n'en est pas un
    if (($Valeur -isnot [string]) -or ([string]$Valeur).Length -eq 0) { return '?' }
    $t = [regex]::Replace([string]$Valeur, '[^A-Za-z0-9._-]', '?')
    if ($t.Length -gt 32) { $t = $t.Substring(0, 32) }
    return $t
}

function ConvertTo-OrdresJsonTexte {
    param([string]$Texte)
    # une chaine JSON toute en ASCII (les accents en \uXXXX), 200 caracteres au plus
    $t = $Texte
    if ($t.Length -gt $script:OrdresDetailMax) { $t = $t.Substring(0, $script:OrdresDetailMax) }
    $sb = New-Object System.Text.StringBuilder
    foreach ($ch in $t.ToCharArray()) {
        $n = [int]$ch
        if ($n -eq 34) { $null = $sb.Append('\"') }
        elseif ($n -eq 92) { $null = $sb.Append('\\') }
        elseif (($n -lt 32) -or ($n -gt 126)) { $null = $sb.Append('\u').Append($n.ToString('x4')) }
        else { $null = $sb.Append($ch) }
    }
    return $sb.ToString()
}

# ------------------------------------------------------------------ l'appel : le seul du module
function Read-OrdresCorps {
    param($Rep, $Chrono, [double]$DelaiS, [switch]$Cedable)
    # le corps d'une reponse 200 : 64 Kio au plus, lu sous le delai de l'appel en tout (chaque lecture est une tache attendue au plus le temps restant : le jeton
    # d'annulation n'est pas honore sous .NET Framework) ; une taille annoncee de plus de 64 Kio, un delai depasse ou une erreur : $null
    try {
        $annonce = $Rep.Content.Headers.ContentLength
        if (($null -ne $annonce) -and ([long]$annonce -gt $script:OrdresReponseMax)) { return $null }
        $flux = $Rep.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        try {
            $buf = New-Object byte[] ($script:OrdresReponseMax + 1)
            $lu = 0
            while ($lu -lt $buf.Length) {
                $reste = [int](($DelaiS * 1000) - $Chrono.ElapsedMilliseconds)
                if ($reste -le 0) { return $null }
                $t = $flux.ReadAsync($buf, $lu, $buf.Length - $lu)
                if ($Cedable) {
                    # le corps d'un rapport de diagnostic s'attend par tranches d'une seconde
                    while (-not $t.Wait([Math]::Max(1, [Math]::Min(1000, $reste)))) {
                        $reste = [int](($DelaiS * 1000) - $Chrono.ElapsedMilliseconds)
                        if (($reste -le 0) -or (Test-OrdresCeder)) { return $null }
                    }
                }
                elseif (-not $t.Wait($reste)) { return $null }
                $n = [int]$t.Result
                if ($n -le 0) { break }
                $lu += $n
            }
        }
        finally { $flux.Dispose() }
        if ($lu -gt $script:OrdresReponseMax) { return $null }
        $res = New-Object byte[] $lu
        [System.Array]::Copy($buf, $res, $lu)
        return , $res
    }
    catch { return $null }
}

function Invoke-OrdresRequete {
    param([string]$Methode, [string]$Adresse, $Cfg, [string]$Version, [string]$Json, [double]$DelaiS, [switch]$LireCorps, $Entetes = $null, [string]$TypeContenu = 'application/json', [switch]$Cedable)
    # le seul appel reseau du module (GET : l'attente des ordres ; POST : le resultat d'un ordre, l'etat du serveur, ou un rapport de diagnostic : $Json est le corps,
    # $TypeContenu son type), pas de redirection suivie, pas d'Expect: 100-continue,
    # un delai reel de $DelaiS secondes (en-tetes et corps) ; rend { Code (0 si aucune reponse) ; Octets (le corps d'un 200 du GET, ou d'un 200 de POST si $LireCorps, ou $null) ; Erreur (le type de l'erreur) }
    # $Entetes : des en-tetes de plus (table nom -> valeur), ou $null ; $Cedable : l'attente s'arrete au signal de cession (un GET l'est toujours)
    $res = [pscustomobject]@{ Code = 0; Octets = $null; Erreur = '' }
    $aCote = $null
    $client = $null
    $req = $null
    $rep = $null
    $script:OrdresAppels++
    if (($script:OrdresDelaiMaxS -gt 0) -and ($Methode -ne 'GET')) { $DelaiS = [Math]::Min($DelaiS, [double]$script:OrdresDelaiMaxS) }
    try {
        $chrono = [System.Diagnostics.Stopwatch]::StartNew()
        $h = New-Object System.Net.Http.HttpClientHandler
        $h.AllowAutoRedirect = $false
        $client = New-Object System.Net.Http.HttpClient($h)
        $client.Timeout = [TimeSpan]::FromSeconds($DelaiS)
        $verbe = [System.Net.Http.HttpMethod]::Get
        if ($Methode -eq 'POST') { $verbe = [System.Net.Http.HttpMethod]::Post }
        $req = New-Object System.Net.Http.HttpRequestMessage($verbe, $Adresse)
        $null = $req.Headers.TryAddWithoutValidation('Authorization', 'Bearer ' + $Cfg.Jeton)
        if ($Methode -eq 'GET') {
            $pil = '0'
            if ($Cfg.MajPilotage) { $pil = '1' }
            $null = $req.Headers.TryAddWithoutValidation('X-RR-Agent-Version', $Version)
            $null = $req.Headers.TryAddWithoutValidation('X-RR-Agent-Mode', [string]$Cfg.MajMode)
            $null = $req.Headers.TryAddWithoutValidation('X-RR-Agent-Pilotage', $pil)
            $types = $script:OrdresTypes
            if ($Cfg.PilotageServeur -and ($null -ne $script:OrdresMission)) { $types += ',' + $script:OrdresTypesMission }
            # l'arret de la machine (1.14.0) : sous Windows, les deux cases cochees
            $arretMachine = '0'
            $case = $Cfg.PSObject.Properties['ArretMachine']
            if (($null -ne $script:OrdresArretOrdre) -and $Cfg.PilotageServeur -and ($null -ne $case) -and $case.Value) {
                $arretMachine = '1'
                $types += ',' + $script:OrdresTypesMachine
            }
            $null = $req.Headers.TryAddWithoutValidation('X-RR-Agent-Ordres', $types)
            $pilServeur = '0'
            if ($Cfg.PilotageServeur) { $pilServeur = '1' }
            $null = $req.Headers.TryAddWithoutValidation('X-RR-Agent-Pilotage-Serveur', $pilServeur)
            $null = $req.Headers.TryAddWithoutValidation('X-RR-Agent-Arret-Machine', $arretMachine)
        }
        else {
            $contenu = [System.Net.Http.ByteArrayContent]::new([byte[]]($script:OrdresUtf8.GetBytes($Json)))
            $contenu.Headers.ContentType = [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse($TypeContenu)
            $req.Content = $contenu
        }
        if ($null -ne $Entetes) { foreach ($k in $Entetes.Keys) { $null = $req.Headers.TryAddWithoutValidation([string]$k, [string]$Entetes[$k]) } }
        $req.Headers.ExpectContinue = $false
        $tache = $client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead)
        if (($Methode -eq 'GET') -or $Cedable) {
            # l'attente d'un GET (et, depuis la 1.10.0, du POST d'un rapport de diagnostic) se fait par tranches d'une seconde (version 1.9.0) : au signal de cession, l'appel est abandonne
            $limiteMs = [long](($DelaiS * 1000) + 1000)
            $aCote = New-Object System.Diagnostics.Stopwatch          # le temps pris par ce qui se fait a cote du GET ne lui est pas compte
            while (-not $tache.Wait([int][Math]::Max(1, [Math]::Min(1000, $limiteMs + $aCote.ElapsedMilliseconds - $chrono.ElapsedMilliseconds)))) {
                if (Test-OrdresCeder) {
                    $client.CancelPendingRequests()
                    try { $null = $tache.Wait(500) } catch { }          # l'exception de la tache annulee est lue ici
                    $res.Erreur = 'cede'
                    return $res
                }
                if (($Methode -eq 'GET') -and ($null -ne $script:OrdresACote)) {
                    $aCote.Start()
                    $null = & $script:OrdresACote
                    $aCote.Stop()
                }
                if (($Methode -eq 'GET') -and $script:OrdresArretPret -and (-not $tache.IsCompleted)) {          # le preavis d'un arret de la machine est fini : l'attente s'arrete
                    $client.CancelPendingRequests()
                    try { $null = $tache.Wait(500) } catch { }
                    $res.Erreur = 'arret'
                    return $res
                }
                if (($chrono.ElapsedMilliseconds - $aCote.ElapsedMilliseconds) -ge $limiteMs) { $res.Erreur = 'delai'; return $res }
            }
        }
        elseif (-not $tache.Wait([int](($DelaiS * 1000) + 1000))) { $res.Erreur = 'delai'; return $res }
        $rep = $tache.Result
        $res.Code = [int]$rep.StatusCode
        $delaiCorps = $DelaiS
        if (($script:OrdresDelaiMaxS -gt 0) -and ($Methode -eq 'GET')) { $delaiCorps = [Math]::Min($delaiCorps, $chrono.Elapsed.TotalSeconds + $script:OrdresDelaiMaxS) }
        if (($Methode -eq 'GET') -and ($null -ne $aCote)) { $delaiCorps += $aCote.Elapsed.TotalSeconds }
        if ((($Methode -eq 'GET') -or $LireCorps) -and ($res.Code -eq 200)) { $res.Octets = (Read-OrdresCorps -Rep $rep -Chrono $chrono -DelaiS $delaiCorps -Cedable:$Cedable) }
        return $res
    }
    catch {
        $res.Code = 0
        $res.Octets = $null
        $res.Erreur = (Get-ErreurInterne -Ex $_.Exception).GetType().Name
        return $res
    }
    finally {
        if ($null -ne $rep) { $rep.Dispose() }
        if ($null -ne $req) { $req.Dispose() }
        if ($null -ne $client) { $client.Dispose() }
        if ($null -ne $script:OrdresApres) { $null = & $script:OrdresApres }
    }
}

function ConvertFrom-OrdresReponse {
    param($Octets)
    # le corps du 200 -> { Liste } (les elements du tableau " ordres ", peut etre vide) ; $null si le corps est absent, trop gros ou hors forme
    try {
        if (($null -eq $Octets) -or ($Octets.Length -eq 0) -or ($Octets.Length -gt $script:OrdresReponseMax)) { return $null }
        $texte = $script:OrdresUtf8.GetString([byte[]]$Octets).TrimStart([char]0xFEFF)
        $o = ConvertFrom-Json -InputObject $texte
        if (($null -eq $o) -or ($o -isnot [System.Management.Automation.PSCustomObject])) { return $null }
        $p = $o.PSObject.Properties['ordres']
        if (($null -eq $p) -or ($p.Value -isnot [System.Array])) { return $null }
        return [pscustomobject]@{ Liste = @($p.Value) }
    }
    catch { return $null }
}

function Get-OrdresElement {
    param($X)
    # un element de la liste -> { Id ('' si hors forme) ; Type (texte, ou '') }
    $res = [pscustomobject]@{ Id = ''; Type = '' }
    if (($null -eq $X) -or ($X -isnot [System.Management.Automation.PSCustomObject])) { return $res }
    $pi = $X.PSObject.Properties['id']
    if (($null -ne $pi) -and ($pi.Value -is [string]) -and ([regex]::IsMatch([string]$pi.Value, '\A[A-Za-z0-9-]{1,64}\z'))) { $res.Id = [string]$pi.Value }
    $pt = $X.PSObject.Properties['type']
    if (($null -ne $pt) -and ($pt.Value -is [string])) { $res.Type = [string]$pt.Value }
    return $res
}

# ------------------------------------------------------------------ le rapport de diagnostic (1.10.0)
function Send-OrdresDiagnostic {
    param($Cfg, [string]$Texte, [string]$Origine, [string]$Version, [string]$Id = '', [double]$DelaiS, [switch]$Cedable)
    # un POST du rapport (texte UTF-8), pour l'ordre (" ordre ") comme pour l'assistant (" assistant ") ; jamais de nouvel essai. Rend { Envoye (vrai : 200 et un id
    # conforme) ; Code (0 sans reponse) ; Erreur ; Kio }
    $res = [pscustomobject]@{ Envoye = $false; Code = 0; Erreur = ''; Kio = [int][Math]::Ceiling($script:OrdresUtf8.GetByteCount($Texte) / 1024.0) }
    $base = Get-OrdresAdresse -AdresseRrlog $Cfg.Adresse
    if ($null -eq $base) { $res.Erreur = 'adresse sans /rrlog final'; return $res }
    $adresse = $base.Substring(0, $base.Length - 'ordres'.Length) + 'diagnostic'
    $entetes = @{ 'X-RR-Agent-Version' = $Version; 'X-RR-Agent-Origine' = $Origine }
    if ($Id.Length -gt 0) { $entetes['X-RR-Agent-Ordre'] = $Id }
    $appels = $script:OrdresAppels
    $r = Invoke-OrdresRequete -Methode 'POST' -Adresse $adresse -Cfg $Cfg -Version $Version -Json $Texte -DelaiS $DelaiS -LireCorps -Entetes $entetes -TypeContenu 'text/plain; charset=utf-8' -Cedable:$Cedable
    $script:OrdresAppels = $appels          # le compte du canal ne porte que les ordres
    $res.Code = $r.Code
    $res.Erreur = $r.Erreur
    if (($r.Code -eq 200) -and ($null -ne $r.Octets)) {
        try {
            $o = ConvertFrom-Json -InputObject ($script:OrdresUtf8.GetString([byte[]]$r.Octets))
            $p = $o.PSObject.Properties['id']
            if (($null -ne $p) -and ($p.Value -is [string]) -and ([regex]::IsMatch([string]$p.Value, '\A[A-Za-z0-9-]{1,64}\z'))) { $res.Envoye = $true }
        }
        catch { }
    }
    return $res
}

function Invoke-OrdreDiagnostic {
    param($Cfg, [string]$Paquet, [string]$Id)
    # fabrique le rapport et l'envoie ; toute panne est un " echec ", jamais une erreur du passage
    $e = [string][char]0xE9
    $res = [pscustomobject]@{ Statut = 'echec'; Detail = ('rapport non envoy' + $e); Installee = $false }
    $texte = $null
    try {
        . (Join-Path $PSScriptRoot 'readyroom_diagnostic.ps1')          # charge seulement quand il sert
        $config = $script:OrdresConfig
        if ([string]::IsNullOrEmpty($config)) { $config = [System.IO.Path]::Combine($Paquet, 'envoi', 'readyroom_envoi.json') }
        $journal = $script:OrdresJournalChemin
        if ([string]::IsNullOrEmpty($journal)) { $journal = [System.IO.Path]::Combine($Paquet, 'envoi', 'readyroom_envoi.log') }
        $texte = Get-DiagRapport -Paquet $Paquet -Config $config -Journal $journal -Origine 'order' -Jetons @($Cfg.Jeton) -Ceder { Test-OrdresCeder }
    }
    catch {
        Write-OrdresLog ('diagnostic : rapport non fabrique (' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name + ')')
        return $res
    }
    $abandon = 'diagnostic : rapport abandonne, une autre passe demande la main'
    if (($null -eq $texte) -or (Test-OrdresCeder)) {
        Write-OrdresLog $abandon
        return $res
    }
    $delai = [Math]::Min([double]$script:OrdresDelaiDiagnosticS, $script:OrdresReseauFinS - $script:Debut.Elapsed.TotalSeconds)
    if ($delai -lt $script:OrdresPostMinS) {
        Write-OrdresLog 'diagnostic : rapport non envoye, trop tard dans ce passage'
        return $res
    }
    $envoi = Send-OrdresDiagnostic -Cfg $Cfg -Texte $texte -Origine 'ordre' -Version (Get-OrdresVersion -Paquet $Paquet) -Id $Id -DelaiS $delai -Cedable
    if ((-not $envoi.Envoye) -and (Test-OrdresCeder)) {
        Write-OrdresLog $abandon
        return $res
    }
    if ($envoi.Envoye) {
        $res.Statut = 'fait'
        $res.Detail = 'rapport envoy' + $e + ', ' + $envoi.Kio + ' Kio'
    }
    elseif (($envoi.Code -ne 0) -and ($envoi.Code -ne 200)) { $res.Detail = 'rapport refus' + $e + ' (' + $envoi.Code + ')' }
    return $res
}

# ------------------------------------------------------------------ les ordres gardes : la seule ecriture du module
function Get-OrdresGardeChemin {
    return [System.IO.Path]::Combine($PSScriptRoot, 'readyroom_envoi.ordres')
}

function Clear-OrdresGardes {
    try { [System.IO.File]::Delete((Get-OrdresGardeChemin)) } catch { }
}

function Read-OrdresGardes {
    # les ordres gardes, dans l'ordre de reception : { Id ; Type ; Instant (le texte) ; Recu (UTC) }. Un fichier illisible, de plus de 64 Kio ou hors forme
    # (type, identifiant, instant) est efface, une ligne au journal.
    $res = New-Object System.Collections.ArrayList
    $f = Get-OrdresGardeChemin
    if (-not [System.IO.File]::Exists($f)) { return , $res }
    try {
        if ((New-Object System.IO.FileInfo($f)).Length -gt $script:OrdresGardeOctets) { throw 'taille' }
        $t = [System.IO.File]::ReadAllText($f, $script:OrdresUtf8)
        if (($t.Length -gt 0) -and (-not $t.EndsWith("`n"))) { throw 'coupe' }
        foreach ($l in $t.Split([char]10)) {
            $l = $l.TrimEnd([char]13)
            if ($l.Length -eq 0) { continue }
            $c = $l.Split([char]9)
            if (($c.Length -ne 3) -or ($c[0] -notmatch '\A[A-Za-z0-9-]{1,64}\z') -or (@($script:OrdresGardeTypes.Split(',')) -cnotcontains $c[1])) { throw 'forme' }
            # la date est relue comme un texte, la meme sous 5.1 et 7 ; une date hors forme leve
            $recu = [DateTime]::ParseExact($c[2], "yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture, ([System.Globalization.DateTimeStyles]::AssumeUniversal -bor [System.Globalization.DateTimeStyles]::AdjustToUniversal))
            $null = $res.Add([pscustomobject]@{ Id = $c[0]; Type = $c[1]; Instant = $c[2]; Recu = $recu })
        }
    }
    catch {
        Write-OrdresLog 'ordres gardes : fichier illisible ou hors forme, ignore et efface'
        Clear-OrdresGardes
        $res.Clear()
    }
    return , $res
}

function Write-OrdresGardes {
    param($Liste)
    # ecrit a cote puis renomme ; vide : le fichier est efface. Faux si ce n'est pas possible.
    $f = Get-OrdresGardeChemin
    try {
        if (@($Liste).Count -eq 0) {
            if ([System.IO.File]::Exists($f)) { [System.IO.File]::Delete($f) }
            return $true
        }
        $t = ''
        foreach ($g in @($Liste)) { $t += $g.Id + "`t" + $g.Type + "`t" + $g.Instant + "`n" }
        $tmp = $f + '.tmp'
        [System.IO.File]::WriteAllText($tmp, $t, $script:OrdresUtf8)
        if ([System.IO.File]::Exists($f)) { [System.IO.File]::Delete($f) }
        [System.IO.File]::Move($tmp, $f)
        return $true
    }
    catch { return $false }
}
# ------------------------------------------------------------------ fin de l'ecriture

function Test-OrdresTard {
    param([string]$Type)
    # la borne de depart de ce type est passee
    $s = $script:Debut.Elapsed.TotalSeconds
    if ($Type -ceq 'rrlog') { return ($s -ge $script:OrdresRrlogMaxS) }
    if ($Type -ceq 'agent-maj') { return ($s -ge $script:OrdresMajMaxS) }
    if ($Type -ceq 'diagnostic') { return ($s -ge $script:OrdresDiagnosticMaxS) }
    return $false
}

function Add-OrdreGarde {
    param([string]$Id, [string]$Type)
    # 'garde', 'plein' (30 au plus) ou 'ecriture' (le fichier ne s'ecrit pas)
    $l = Read-OrdresGardes
    foreach ($g in $l) { if ($g.Id -ceq $Id) { return 'garde' } }
    if ($l.Count -ge $script:OrdresGardeNb) { return 'plein' }
    $null = $l.Add([pscustomobject]@{ Id = $Id; Type = $Type; Instant = [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture) })
    if (Write-OrdresGardes -Liste $l) { return 'garde' }
    return 'ecriture'
}

function Test-OrdreGarde {
    param([string]$Id)
    foreach ($g in (Read-OrdresGardes)) { if ($g.Id -ceq $Id) { return $true } }
    return $false
}

function Invoke-OrdresGardes {
    param($Cfg, [string]$Paquet, [string]$Base)
    # a l'ouverture du canal, avant le premier GET : les ordres gardes, dans l'ordre de reception, sous les memes bornes ; chacun est retire du fichier AVANT
    # d'etre joue (un passage coupe ne le rejoue jamais). Encore trop tard : il reste garde. Rend '' ou la raison de fermer le canal.
    if (($null -ne $script:OrdresArretOccupe) -and (& $script:OrdresArretOccupe)) { return '' }          # un arret de la machine court : rien de garde n'est joue
    foreach ($g in (Read-OrdresGardes)) {
        if (Test-OrdresCeder) { return 'cede' }
        $age = ([DateTime]::UtcNow - $g.Recu).TotalSeconds
        $perime = (($age -gt $script:OrdresGardeMaxS) -or ($age -lt 0))
        if (-not $perime) {
            if (($script:Debut.Elapsed.TotalSeconds -ge $script:OrdresFinS) -or (Test-OrdresTard -Type $g.Type) -or ($script:OrdresTraites -ge $script:OrdresParPassage)) { continue }
        }
        $reste = @(foreach ($x in (Read-OrdresGardes)) { if ($x.Id -cne $g.Id) { $x } })
        if (-not (Write-OrdresGardes -Liste $reste)) {
            Write-OrdresLog 'ordres gardes : le fichier ne s ecrit pas, rien n est joue'
            return ''
        }
        $script:OrdresIds[$g.Id] = $true
        if ($perime) {
            $r = [pscustomobject]@{ Statut = 'refuse'; Detail = 'trop tard : redemander'; Installee = $false }
        }
        else {
            $r = Invoke-OrdreUn -Cfg $Cfg -Paquet $Paquet -Type $g.Type -Id $g.Id
            $script:OrdresTraites++
        }
        Write-OrdresLog ('ordre ' + $g.Id + ' ' + $g.Type + ' : ' + $r.Statut)
        $null = Send-OrdresResultat -Cfg $Cfg -Base $Base -Id $g.Id -Version (Get-OrdresVersion -Paquet $Paquet) -Resultat $r
        if ($r.Installee) { return 'mise a jour installee' }          # les ordres encore gardes attendent le passage suivant, joues par le nouveau code
    }
    return ''
}

# ------------------------------------------------------------------ les ordres
function Invoke-OrdreUn {
    param($Cfg, [string]$Paquet, [string]$Type, [string]$Id = '')
    # execute UN ordre ; rend { Statut (fait | refuse | echec) ; Detail ; Installee }. Une exception : echec, le type de l'exception seul.
    $res = [pscustomobject]@{ Statut = 'fait'; Detail = ''; Installee = $false }
    try {
        if ($Type -ceq 'rrlog') {
            if ($script:Debut.Elapsed.TotalSeconds -ge $script:OrdresRrlogMaxS) {
                $res.Statut = 'refuse'
                $res.Detail = 'trop tard dans ce passage : redemander'
                return $res
            }
            $script:DernierePasse = $null
            # la borne du canal : aucun envoi ne commence apres 225 s, le delai d'un envoi est ramene au temps restant jusqu'a 285 s (le script d'envoi les lit ;
            # elles sont remises a zero des que l'ordre est fini, quoi qu'il arrive)
            $script:BorneCanalS = $script:OrdresRrlogEnvoiS
            $script:BorneCanalReseauS = $script:OrdresReseauFinS
            $script:BorneCanalJouee = $false
            try { Invoke-Passe -Cfg $Cfg }
            finally {
                $script:BorneCanalS = $null
                $script:BorneCanalReseauS = $null
            }
            $n = $script:DernierePasse
            $e = [string][char]0xE9
            if ($null -ne $n) {
                $res.Detail = 'envoy' + $e + 's ' + $n.envoye + ', sans joueur ' + $n.sansjoueur + ', refus' + $e + 's ' + $n.refuse + ', ' + $e + 'checs ' + $n.echec + ', en cours ' + $n.attente
            }
            else { $res.Detail = 'passe faite' }
            if ($script:BorneCanalJouee) { $res.Detail += ', borne atteinte' }
        }
        elseif ($Type -ceq 'agent-maj') {
            $maj = [System.IO.Path]::Combine($Paquet, 'maj.json')
            if ((-not $script:MajDispo) -or (-not [System.IO.File]::Exists($maj))) {
                $res.Statut = 'echec'
                $res.Detail = 'mise a jour indisponible'
            }
            elseif ($script:Debut.Elapsed.TotalSeconds -ge $script:OrdresMajMaxS) {
                $res.Statut = 'refuse'
                $res.Detail = 'trop tard dans ce passage : redemander'
            }
            else {
                $avant = Get-OrdresVersion -Paquet $Paquet
                $appelAvant = Get-OrdresDernierAppel -Paquet $Paquet
                $c = [pscustomobject]@{
                    Adresse = $Cfg.Adresse; Jeton = $Cfg.Jeton; Dossier = $Cfg.Dossier; MajMode = $Cfg.MajMode; MajPilotage = $Cfg.MajPilotage
                    RacineSavedGames = (Get-RacineSavedGames -Cfg $Cfg)
                }
                # dernier_appel est a la seconde, et le passage vient souvent d'appeler la version (un ordre garde est rejoue juste apres) : dans la meme seconde, l'appel de l'ordre passerait pour sans effet
                $t = [DateTime]::MinValue
                if ([DateTime]::TryParse($appelAvant, [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::AdjustToUniversal -bor [System.Globalization.DateTimeStyles]::AssumeUniversal, [ref]$t)) {
                    while ((([DateTime]::UtcNow - $t).TotalSeconds -ge 0) -and (([DateTime]::UtcNow - $t).TotalSeconds -lt 1)) { [System.Threading.Thread]::Sleep(100) }
                }
                Invoke-MajSurPasse -Cfg $c -Paquet $Paquet -ApresEnvoi $true
                if ((Get-OrdresDernierAppel -Paquet $Paquet) -ceq $appelAvant) {
                    # l'appel n'a rien ecrit (pose interrompue, adresse sans rrlog final...) : l'etat lu serait celui d'avant
                    $res.Statut = 'echec'
                    $res.Detail = 'appel sans effet'
                }
                else {
                    $etat = Get-OrdresEtatMaj -Paquet $Paquet
                    $res.Detail = $etat
                    if (($etat -ceq 'installee') -and ((Get-OrdresVersion -Paquet $Paquet) -cne $avant)) { $res.Installee = $true }
                }
            }
        }
        elseif ($Type -ceq 'agent-version') {
            $res.Detail = (Get-OrdresEtatMaj -Paquet $Paquet)
        }
        elseif ($Type -ceq 'diagnostic') {
            if ($script:Debut.Elapsed.TotalSeconds -ge $script:OrdresDiagnosticMaxS) {
                $res.Statut = 'refuse'
                $res.Detail = 'trop tard dans ce passage : redemander'
            }
            else { $res = Invoke-OrdreDiagnostic -Cfg $Cfg -Paquet $Paquet -Id $Id }
        }
        else {
            $res.Statut = 'refuse'
            $res.Detail = 'ordre inconnu de cette version'
        }
    }
    catch {
        $res.Statut = 'echec'
        $res.Detail = (Get-ErreurInterne -Ex $_.Exception).GetType().Name
        $res.Installee = $false
    }
    return $res
}

function Send-OrdresResultat {
    param($Cfg, [string]$Base, [string]$Id, [string]$Version, $Resultat, [double]$DelaiMaxS = 0)
    # le POST du resultat d'un ordre : 200, 201 et 404 sont la suite ; autre chose : une ligne, jamais de nouvel essai. $DelaiMaxS (> 0) raccourcit le delai.
    # Rend faux quand le POST est parti et n'a eu aucune reponse.
    $delai = [Math]::Min([double]$script:OrdresDelaiPostS, $script:OrdresPostFinS - $script:Debut.Elapsed.TotalSeconds)
    if ($DelaiMaxS -gt 0) { $delai = [Math]::Min($delai, $DelaiMaxS) }
    if ($delai -lt $script:OrdresPostMinS) {
        Write-OrdresLog ('resultat de ' + $Id + ' : pas envoye, trop tard dans ce passage')
        return $true
    }
    $json = '{"statut":"' + $Resultat.Statut + '","detail":"' + (ConvertTo-OrdresJsonTexte -Texte $Resultat.Detail) + '","version":"' + (ConvertTo-OrdresJsonTexte -Texte $Version) + '"}'
    $r = Invoke-OrdresRequete -Methode 'POST' -Adresse ($Base + '/' + $Id) -Cfg $Cfg -Version $Version -Json $json -DelaiS $delai
    if (($r.Code -eq 200) -or ($r.Code -eq 201) -or ($r.Code -eq 404)) { return $true }
    if ($r.Code -eq 0) {
        Write-OrdresLog ('resultat de ' + $Id + ' : aucune reponse (' + $r.Erreur + '), pas de nouvel essai')
        return $false
    }
    Write-OrdresLog ('resultat de ' + $Id + ' : reponse ' + $r.Code + ', pas de nouvel essai')
    return $true
}

function Test-OrdresDeMission {
    param([string]$Type)
    # les ordres de mission, et ceux de l'arret de la machine qui en suivent les regles : servis d'abord, jamais gardes
    return ((@($script:OrdresTypesMission.Split(',')) -ccontains $Type) -or (@($script:OrdresTypesMachine.Split(',')) -ccontains $Type))
}

function Invoke-OrdreMission {
    param($X, [string]$Id, [string]$Type, [double]$RecuS)
    # $null : depose (ou rendu par le suivi) ; sinon le resultat a rendre tout de suite. Sans le module (case decochee) : refuse.
    try {
        $machine = (@($script:OrdresTypesMachine.Split(',')) -ccontains $Type)
        $depot = $script:OrdresMission
        if ($machine) { $depot = $script:OrdresArretOrdre }
        if ($null -eq $depot) {
            return [pscustomobject]@{ Statut = 'refuse'; Detail = ('refus' + [char]0xE9 + ' sur le serveur'); Installee = $false }
        }
        return (& $depot $X $Id $Type $RecuS)
    }
    catch { return [pscustomobject]@{ Statut = 'echec'; Detail = (Get-ErreurInterne -Ex $_.Exception).GetType().Name; Installee = $false } }
}

function Invoke-OrdresListe {
    param($Cfg, [string]$Paquet, [string]$Base, [string]$Version, $Liste)
    # les ordres d'une reponse, un a un dans l'ordre recu, chacun rendu par son POST avant le suivant ; rend { Traites ; Ferme ('' ou la raison de la fermeture du canal) }.
    # Un ordre remis mais ecarte (deja traite dans ce passage, au-dela du dixieme, le canal ferme, trop d'ordres dans ce passage) recoit un POST "refuse" (les 30 premiers
    # elements de la reponse au plus), tant que la regle du reseau le permet ; un element sans identifiant valable est ignore (rien a quoi repondre).
    # Un ordre de mission (pause-auto compris) n'est pas ecarte par un canal que la duree ferme (1.12.0) ; ferme autrement : " trop tard : redemander ".
    $res = [pscustomobject]@{ Traites = 0; Ferme = '' }
    $total = @($Liste).Count
    $vus = 0
    $dit = $false
    $ditDuree = $false
    $recu = $script:Debut.Elapsed.TotalSeconds
    # les ordres de mission passent avant les autres d'une meme reponse, chacun dans l'ordre recu
    $premiers = @(); $autres = @()
    foreach ($x in @($Liste)) { if (Test-OrdresDeMission (Get-OrdresElement -X $x).Type) { $premiers += , $x } else { $autres += , $x } }
    foreach ($x in @($premiers + $autres)) {
        $vus++
        if ($vus -gt $script:OrdresParPassage) {
            Write-OrdresLog ('plus de ' + $script:OrdresParPassage + ' elements dans la reponse : les ' + ($total - $script:OrdresParPassage) + ' derniers sont ignores sans reponse')
            break
        }
        if (($vus -gt $script:OrdresMax) -and (-not $dit)) {
            $dit = $true
            Write-OrdresLog ('plus de ' + $script:OrdresMax + ' ordres dans la reponse : les ' + ($total - $script:OrdresMax) + ' suivants sont ignores (refuses)')
        }
        $el = Get-OrdresElement -X $x
        if ($el.Id.Length -eq 0) { Write-OrdresLog 'ordre ignore : identifiant hors forme'; continue }
        # le signal de cession ferme le canal entre deux ordres, jamais pendant un ordre
        if (($res.Ferme.Length -eq 0) -and (Test-OrdresCeder)) { $res.Ferme = 'cede' }
        $mission = Test-OrdresDeMission $el.Type
        if ($mission -and ($null -ne $script:OrdresMissionConnu) -and (& $script:OrdresMissionConnu $el.Id)) {
            # deja depose ou rendu : ni rejoue, ni refuse (un refus apres coup dementirait ce qui est joue)
            Write-OrdresLog ('ordre ' + $el.Id + ' : deja depose')
            continue
        }
        if ($mission -and ($null -ne $script:OrdresArretConnu) -and (& $script:OrdresArretConnu $el.Id)) {          # l'ordre d'arret deja pris : de meme
            Write-OrdresLog ('ordre ' + $el.Id + ' : deja pris')
            continue
        }
        if ((-not $mission) -and (Test-OrdreGarde -Id $el.Id)) {
            # deja garde : ni garde deux fois, ni refuse, il sera joue
            Write-OrdresLog ('ordre ' + $el.Id + ' : deja garde')
            continue
        }
        $ecarte = ''
        if ($script:OrdresIds.ContainsKey($el.Id)) { $ecarte = 'deja traite' }
        elseif (($null -ne $script:OrdresArretOccupe) -and (@($script:OrdresTypesMachine.Split(',')) -cnotcontains $el.Type) -and (& $script:OrdresArretOccupe)) { $ecarte = 'trop tard : redemander' }
        elseif ($vus -gt $script:OrdresMax) { $ecarte = 'au-dela de dix ordres' }
        elseif (($res.Ferme.Length -gt 0) -or ($script:Debut.Elapsed.TotalSeconds -ge $script:OrdresFinS)) {
            if ($res.Ferme.Length -eq 0) { $res.Ferme = 'duree' }
            if (-not $mission) {
                if (($res.Ferme -ceq 'duree') -and (-not $ditDuree)) {
                    $ditDuree = $true
                    Write-OrdresLog ('ordres non traites : le canal s arrete a ' + $script:OrdresFinS + ' s')
                }
                $ecarte = 'canal ferme'
            }
            elseif ($res.Ferme -cne 'duree') { $ecarte = 'trop tard : redemander' }          # ferme par la duree : joue comme un autre
        }
        if (($ecarte.Length -eq 0) -and ($script:OrdresTraites -ge $script:OrdresParPassage)) { $ecarte = 'trop d ordres dans ce passage' }
        # recu trop tard (borne du type passee, ou canal ferme par la duree) : garde pour le passage suivant, sans POST ; jamais un ordre de mission
        $detail = $ecarte
        if ((@($script:OrdresGardeTypes.Split(',')) -ccontains $el.Type) -and ((($ecarte.Length -eq 0) -and (Test-OrdresTard -Type $el.Type)) -or (($ecarte -ceq 'canal ferme') -and ($res.Ferme -ceq 'duree')))) {
            $garde = Add-OrdreGarde -Id $el.Id -Type $el.Type
            if ($garde -ceq 'garde') {
                Write-OrdresLog ('ordre ' + $el.Id + ' ' + $el.Type + ' : garde pour le passage suivant')
                continue
            }
            if ($garde -ceq 'ecriture') {
                $ecarte = 'garde impossible'
                $detail = 'trop tard dans ce passage : redemander'
            }
        }
        if ($ecarte.Length -gt 0) {
            Write-OrdresLog ('ordre ' + $el.Id + ' ' + (ConvertTo-OrdresMot -Valeur $el.Type) + ' : refuse (' + $ecarte + ')')
            $r = [pscustomobject]@{ Statut = 'refuse'; Detail = $detail; Installee = $false }
            # le signal de cession est la (un autre passage attend le verrou), quelle que soit la raison de la fermeture : chaque refus a un delai court, et le
            # premier sans reponse arrete les suivants
            $delaiMax = 0
            if (Test-OrdresCeder) { $delaiMax = $script:OrdresDelaiCedeS }
            $repondu = Send-OrdresResultat -Cfg $Cfg -Base $Base -Id $el.Id -Version (Get-OrdresVersion -Paquet $Paquet) -Resultat $r -DelaiMaxS $delaiMax
            if ((-not $repondu) -and ($delaiMax -gt 0)) {
                Write-OrdresLog 'cede : pas de reponse, les refus suivants ne sont pas envoyes'
                break
            }
            continue
        }
        $script:OrdresIds[$el.Id] = $true
        if ($mission) {
            # un ordre de mission ne bloque pas le canal : depose, son resultat viendra par le suivi
            $r = Invoke-OrdreMission -X $x -Id $el.Id -Type $el.Type -RecuS $recu
            $res.Traites++
            $script:OrdresTraites++
            if ($null -ne $r) {
                Write-OrdresLog ('ordre ' + $el.Id + ' ' + (ConvertTo-OrdresMot -Valeur $el.Type) + ' : ' + $r.Statut)
                $null = Send-OrdresResultat -Cfg $Cfg -Base $Base -Id $el.Id -Version (Get-OrdresVersion -Paquet $Paquet) -Resultat $r
            }
            continue
        }
        $r = Invoke-OrdreUn -Cfg $Cfg -Paquet $Paquet -Type $el.Type -Id $el.Id
        $res.Traites++
        $script:OrdresTraites++
        Write-OrdresLog ('ordre ' + $el.Id + ' ' + (ConvertTo-OrdresMot -Valeur $el.Type) + ' : ' + $r.Statut)
        $null = Send-OrdresResultat -Cfg $Cfg -Base $Base -Id $el.Id -Version (Get-OrdresVersion -Paquet $Paquet) -Resultat $r
        if ($r.Installee -and ($res.Ferme.Length -eq 0)) { $res.Ferme = 'mise a jour installee' }
    }
    return $res
}

function Wait-OrdresRepli {
    param([double]$Depart)
    # attend que 20 s se soient ecoulees depuis le debut de l'appel ($Depart, en s depuis le depart du passage) ; faux (sans attendre) si le prochain appel
    # ne pourrait plus commencer (plus de 285 s - 20 s = 265 s) : le canal se ferme. L'attente se fait par tranches d'une seconde : au signal de cession, elle s'arrete.
    $cible = $Depart + $script:OrdresRepliS
    if ($cible -gt ($script:OrdresReseauFinS - $script:OrdresGetMinS)) { return $false }
    while (-not (Test-OrdresCeder)) {
        $reste = $cible - $script:Debut.Elapsed.TotalSeconds
        if ($reste -le 0) { break }
        [System.Threading.Thread]::Sleep([int][Math]::Ceiling([Math]::Min(1.0, $reste) * 1000))
        if ($null -ne $script:OrdresACote) { $null = & $script:OrdresACote }
        if ($script:OrdresArretPret) { break }
    }
    return $true
}

# ------------------------------------------------------------------ le canal
function Invoke-Ordres {
    param($Cfg, [string]$Paquet)
    # Le canal : jamais une erreur ici ne sort de cette fonction. Rend rien.
    $debut = $script:Debut.Elapsed.TotalSeconds
    $limiteGet = $script:OrdresReseauFinS - $script:OrdresGetMinS          # 265 s : aucun GET ne commence au-dela
    if ($debut -gt $limiteGet) {
        Write-OrdresLog ('canal non ouvert : le passage dure deja plus de ' + $limiteGet + ' s')
        return
    }
    $base = Get-OrdresAdresse -AdresseRrlog $Cfg.Adresse
    if ($null -eq $base) { Write-OrdresLog 'adresse sans /rrlog final : canal non ouvert'; return }
    $script:OrdresAppels = 0
    $script:OrdresTraites = 0
    $script:OrdresIds = @{}
    $raison = ''
    Write-OrdresLog 'canal ouvert'
    try {
        $version = Get-OrdresVersion -Paquet $Paquet
        $adresseGet = $base + '?attente=' + $script:OrdresAttenteS
        $raison = Invoke-OrdresGardes -Cfg $Cfg -Paquet $Paquet -Base $base          # avant le premier GET
        while ($raison.Length -eq 0) {
            if (Test-OrdresCeder) { $raison = 'cede'; break }
            if ((-not $script:OrdresArretPret) -and ($null -ne $script:OrdresACote)) { $null = & $script:OrdresACote }
            # le preavis d'un arret de la machine est fini : plus aucun GET, plus d'etat
            if ($script:OrdresArretPret) { $raison = 'arret de la machine'; break }
            $entetes = $null
            if ($null -ne $script:OrdresAvantGet) { $entetes = & $script:OrdresAvantGet }          # l'etat du serveur, avant le GET : t0 se lit apres lui
            if ($script:OrdresArretPret) { $raison = 'arret de la machine'; break }
            $t0 = $script:Debut.Elapsed.TotalSeconds
            $delaiGet = [Math]::Min([double]$script:OrdresDelaiGetS, $script:OrdresReseauFinS - $t0)
            if ($delaiGet -lt $script:OrdresGetMinS) { $raison = 'duree'; break }
            $r = Invoke-OrdresRequete -Methode 'GET' -Adresse $adresseGet -Cfg $Cfg -Version $version -Json '' -DelaiS $delaiGet -Entetes $entetes
            if ($r.Erreur -ceq 'cede') { $raison = 'cede'; break }
            if ($r.Erreur -ceq 'arret') { $raison = 'arret de la machine'; break }
            $recuA = $script:Debut.Elapsed.TotalSeconds
            $duree = $recuA - $t0
            $code = $r.Code
            $repli = $false         # attendre que 20 s se soient ecoulees depuis le debut de l'appel, puis rappeler
            if ($code -eq 200) {
                $rep = ConvertFrom-OrdresReponse -Octets $r.Octets
                if ($null -eq $rep) {
                    Write-OrdresLog 'reponse 200 hors forme : nouvel appel dans 20 s'
                    $repli = $true
                }
                else {
                    $v = Invoke-OrdresListe -Cfg $Cfg -Paquet $Paquet -Base $base -Version $version -Liste $rep.Liste
                    # entendue : ses ordres sont traites (une annulation comprise), pas ecartes par une cession
                    if (($null -ne $script:OrdresEntendu) -and ($v.Ferme -cne 'cede')) { $null = & $script:OrdresEntendu ($script:Debut.Elapsed.TotalSeconds - $recuA) }
                    if ($v.Ferme.Length -gt 0) { $raison = $v.Ferme; break }
                    if ($v.Traites -eq 0) { if ($duree -lt $script:OrdresRapideS) { $repli = $true } }
                }
            }
            elseif ($code -eq 204) {
                if ($null -ne $script:OrdresEntendu) { $null = & $script:OrdresEntendu 0 }
                if ($duree -lt $script:OrdresRapideS) { $repli = $true }
            }
            elseif ($code -eq 404) { Write-OrdresLog 'reponse 404 : canal absent de cette Ready Room'; $raison = 'canal absent' }
            elseif ($code -eq 401) { Write-OrdresLog 'reponse 401 : jeton refuse'; $raison = 'jeton refuse' }
            elseif ($code -eq 403) { Write-OrdresLog 'reponse 403 : canal refuse'; $raison = 'canal refuse' }
            elseif ($code -eq 0) {
                Write-OrdresLog ('aucune reponse (' + $r.Erreur + ') : nouvel appel dans 20 s')
                $repli = $true
            }
            else {
                Write-OrdresLog ('reponse ' + $code + ' : nouvel appel dans 20 s')
                $repli = $true
            }
            if ((($code -eq 401) -or ($code -eq 403) -or ($code -eq 404)) -and ($null -ne $script:OrdresRefus)) { $null = & $script:OrdresRefus }
            if (($raison.Length -eq 0) -and $repli) {
                if (-not (Wait-OrdresRepli -Depart $t0)) { $raison = 'duree' }
            }
        }
    }
    catch { $raison = 'erreur ' + (Get-ErreurInterne -Ex $_.Exception).GetType().Name }
    Write-OrdresLog ('canal ferme : ' + $script:OrdresAppels + ' appels, ' + $script:OrdresTraites + ' ordres (' + $raison + ')')
}
