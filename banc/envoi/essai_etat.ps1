# Banc de l'etat du serveur : les fonctions de readyroom_etat.ps1 jouees seules (horloge et appels doubles). Usage :
#   pwsh -NoProfile -File essai_etat.ps1 <racine du depot> <dossier temporaire>
# Ecrit <dossier>/resultat.json : { <groupe>: { total, ecarts } }.
param([string]$Racine, [string]$Dossier)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

# les fonctions du script d'envoi et du module de la mise a jour dont le module se sert
foreach ($paire in @(@('readyroom_envoi.ps1', @('Get-ErreurInterne', 'Test-ViolationPartage', 'Test-LienOuJonction')), @('readyroom_maj.ps1', @('Test-EtatLien', 'Get-AgentInstance', 'Get-CheminHook', 'Get-CheminNoyau', 'Get-CheminReglages', 'Get-VersionChargeur', 'Get-VersionHook', 'Get-ModeHook', 'Read-TexteLatin1', 'Read-OctetsPartages')))) {
    $jetons = $null; $erreurs = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $Racine ('envoi/' + $paire[0])), [ref]$jetons, [ref]$erreurs)
    foreach ($nom in $paire[1]) {
        $f = $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $args[0].Name -eq $nom }, $true)[0]
        . ([ScriptBlock]::Create($f.Extent.Text))
    }
}
. (Join-Path $Racine 'envoi/readyroom_etat.ps1')

$res = @{}
function Note-Cas {
    param([string]$Groupe, [string]$Nom, $Obtenu, $Attendu)
    if (-not $res.ContainsKey($Groupe)) { $res[$Groupe] = @{ total = 0; ecarts = (New-Object System.Collections.ArrayList) } }
    $res[$Groupe].total++
    if ([string]$Obtenu -cne [string]$Attendu) { $null = $res[$Groupe].ecarts.Add($Nom + ' : ' + [string]$Obtenu + ' (attendu ' + [string]$Attendu + ')') }
}

# ---- D3
$now = [DateTime]::new(2026, 12, 23, 12, 0, 0, [DateTimeKind]::Utc)
$log = $now.AddMinutes(-7)
function Ligne { param([string]$E, [double]$Age) return [pscustomobject]@{ Etat = $E; Instant = $now.AddSeconds(-$Age); Depuis = '2026-12-23T11:00:00Z'; Joueurs = 4; Mission = 'M' } }
function Rendu { param($R) return (@($R.Etat, $R.Depuis, $R.Mission, $R.Joueurs) | ForEach-Object { if ($null -eq $_) { '-' } else { [string]$_ } }) -join ' ' }
$F = 'en-cours 2026-12-23T11:00:00Z M 4'
$A = 'dcs-arrete 2026-12-23T11:53:00Z - -'
$I = 'inconnu - - -'
foreach ($c in @(
        @('cours 0 s tenu', 'en-cours', 0, 'tenu', $F), @('cours 30 s libre', 'en-cours', 30, 'libre', $F), @('cours 30 s absent', 'en-cours', 30, 'absent', $F),
        @('cours 31 s libre', 'en-cours', 31, 'libre', $A), @('cours 31 s tenu', 'en-cours', 31, 'tenu', $F), @('cours 120 s tenu', 'en-cours', 120, 'tenu', $F),
        @('cours 121 s tenu', 'en-cours', 121, 'tenu', $I), @('cours 121 s libre', 'en-cours', 121, 'libre', $A), @('cours 10 s illisible', 'en-cours', 10, 'illisible', $F),
        @('cours 31 s illisible', 'en-cours', 31, 'illisible', $I), @('futur 60 s', 'en-cours', -60, 'tenu', $F), @('futur 61 s tenu', 'en-cours', -61, 'tenu', $I),
        @('futur 61 s libre', 'en-cours', -61, 'libre', $A),
        @('pause 5 s libre', 'en-pause', 5, 'libre', 'en-pause 2026-12-23T11:00:00Z M 4'), @('pause 100 s tenu', 'en-pause', 100, 'tenu', 'en-pause 2026-12-23T11:00:00Z M 4'),
        @('arretee 0 s tenu', 'mission-arretee', 0, 'tenu', 'mission-arretee 2026-12-23T11:00:00Z - -'), @('arretee 9999 s tenu', 'mission-arretee', 9999, 'tenu', 'mission-arretee 2026-12-23T11:00:00Z - -'),
        @('arretee 0 s libre', 'mission-arretee', 0, 'libre', $A), @('arretee illisible', 'mission-arretee', 0, 'illisible', $I))) {
    Note-Cas 'table' $c[0] (Rendu (Get-EtatInstance -Ligne (Ligne $c[1] $c[2]) -Verrou $c[3] -DernierLog $log -Maintenant $now)) $c[4]
}
Note-Cas 'table' 'sans ligne, libre' (Rendu (Get-EtatInstance -Ligne $null -Verrou 'libre' -DernierLog $log -Maintenant $now)) $A
Note-Cas 'table' 'sans ligne, absent' (Rendu (Get-EtatInstance -Ligne $null -Verrou 'absent' -DernierLog $null -Maintenant $now)) 'dcs-arrete - - -'
Note-Cas 'table' 'sans ligne, tenu' (Rendu (Get-EtatInstance -Ligne $null -Verrou 'tenu' -DernierLog $log -Maintenant $now)) $I

# ---- le verrou
$v = Join-Path $Dossier 'dcs.log'
Note-Cas 'table' 'verrou absent' (Get-EtatVerrou -Chemin $v) 'absent'
Note-Cas 'table' 'verrou dossier absent' (Get-EtatVerrou -Chemin (Join-Path $Dossier 'x/y/dcs.log')) 'absent'
[System.IO.File]::WriteAllText($v, 'x')
Note-Cas 'table' 'verrou libre' (Get-EtatVerrou -Chemin $v) 'libre'
$h = [System.IO.File]::Open($v, 'Open', 'ReadWrite', 'None')
Note-Cas 'table' 'verrou tenu' (Get-EtatVerrou -Chemin $v) 'tenu'
$h.Dispose()
Note-Cas 'table' 'verrou illisible' (Get-EtatVerrou -Chemin $Dossier) 'illisible'

# ---- D2
$t = [char]9
$bonne = @('RRETAT', '1', '2026-12-23T12:00:00Z', 'en-cours', '2026-12-23T11:00:00Z', '4', 'M', 'fin')
Note-Cas 'forme' 'bonne' ($null -ne (ConvertFrom-EtatLigne -Texte (($bonne -join $t) + "`n"))) $true
Note-Cas 'forme' 'CRLF' ($null -ne (ConvertFrom-EtatLigne -Texte (($bonne -join $t) + "`r`n"))) $true
$sansJ = $bonne.Clone(); $sansJ[5] = ''
Note-Cas 'forme' 'sans joueurs' ($null -eq (ConvertFrom-EtatLigne -Texte ($sansJ -join $t)).Joueurs) $true
$i = 0
foreach ($mod in @(@(0, 'RRETA'), @(1, '2'), @(2, '2026-12-23 12:00:00'), @(2, ''), @(3, 'en cours'), @(3, 'dcs-arrete'), @(3, 'EN-COURS'), @(4, 'hier'), @(5, '-1'), @(5, 'x'), @(7, 'fi'))) {
    $l = $bonne.Clone(); $l[$mod[0]] = $mod[1]
    Note-Cas 'forme' ('champ ' + $mod[0] + ' ' + $mod[1]) ($null -eq (ConvertFrom-EtatLigne -Texte ($l -join $t))) $true
}
Note-Cas 'forme' 'un champ de moins' ($null -eq (ConvertFrom-EtatLigne -Texte ($bonne[0..6] -join $t))) $true
Note-Cas 'forme' 'un champ de plus' ($null -eq (ConvertFrom-EtatLigne -Texte (($bonne + 'z') -join $t))) $true
Note-Cas 'forme' 'vide' ($null -eq (ConvertFrom-EtatLigne -Texte '')) $true
Note-Cas 'forme' 'deux lignes' ($null -eq (ConvertFrom-EtatLigne -Texte (($bonne -join $t) + "`n" + ($bonne -join $t)))) $true

# ---- la relecture
$f = Join-Path $Dossier 'etat.txt'
$complete = ($bonne -join $t) + "`n"
$script:EtatRelectureMs = 3000
$c0 = [System.Diagnostics.Stopwatch]::StartNew()
Note-Cas 'relecture' 'absent' ($null -eq (Read-EtatFichier -Chemin $f)) $true
Note-Cas 'relecture' 'absent sans attente' ($c0.ElapsedMilliseconds -lt 1000) $true
[System.IO.File]::WriteAllText($f, $complete.Substring(0, 30))
$job = Start-ThreadJob -ArgumentList $f, $complete -ScriptBlock { param($p, $x) Start-Sleep -Milliseconds 1200; [System.IO.File]::WriteAllText($p, $x) }
$r = Read-EtatFichier -Chemin $f
$null = Wait-Job $job
Note-Cas 'relecture' 'tronquee puis complete' ($(if ($null -ne $r) { $r.Etat } else { '-' })) 'en-cours'
$script:EtatRelectureMs = 100
[System.IO.File]::WriteAllText($f, $complete.Substring(0, 30))
Note-Cas 'relecture' 'tronquee deux fois' ($null -eq (Read-EtatFichier -Chemin $f)) $true
$grosse = $bonne.Clone(); $grosse[6] = 'x' * 5000
[System.IO.File]::WriteAllText($f, ($grosse -join $t) + "`n")
Note-Cas 'relecture' 'plus de 4 Kio' ($null -eq (Read-EtatFichier -Chemin $f)) $true
[System.IO.File]::WriteAllText($f, $complete)
$w = [System.IO.File]::Open($f, 'Open', 'Write', 'ReadWrite')
Note-Cas 'relecture' 'ecrit par un autre' ($null -ne (Read-EtatFichier -Chemin $f)) $true
$w.Dispose()

# ---- le JSON
$j = ConvertTo-EtatInstancesJson -Releve @([pscustomobject]@{ Cle = 'DCS.a'; Nom = ('a"b\c' + [char]0xE9); Etat = 'inconnu'; Depuis = $null; Mission = $null; Joueurs = $null })
Note-Cas 'json' 'forme' $j ('[{"cle":"DCS.a","nom":"a\"b\\c' + [char]0xE9 + '","etat":"inconnu","depuis":null,"mission":null,"joueurs":null,"agent_service":null,"agent_pose":null,"agent_attend":null}]')
Note-Cas 'json' 'vide' (ConvertTo-EtatInstancesJson -Releve @()) '[]'
Note-Cas 'json' 'substitution non coupee' (Limit-EtatTexte -Texte (('x' * 99) + [char]0xD83D + [char]0xDE00)).Length 99

# ---- la cause d'un etat inconnu (1.10.0)
$script:EtatRelectureMs = 1
$u = New-Object System.Text.UTF8Encoding($false)
$script:n = 0
function Instance-Cause {
    # une instance neuve ; $Fichiers : des @(nom, noyau ou ligne H entiere, age en s) ; $Erreur : le texte de erreur.txt
    param([object[]]$Fichiers = @(), [string]$Erreur = '', [string]$Lien = '')
    $script:n++
    $i = Join-Path $Dossier ('cause' + $script:n)
    $rr = [System.IO.Path]::Combine($i, 'Logs', 'ReadyRoom')
    $et = Join-Path $rr 'etat'
    $null = [System.IO.Directory]::CreateDirectory($rr)
    if ($Lien -eq 'etat') { $null = New-Item -ItemType SymbolicLink -Path $et -Target (Join-Path $Dossier 'nulle-part') }
    else { $null = [System.IO.Directory]::CreateDirectory($et) }
    if ($Erreur.Length -gt 0) { [System.IO.File]::WriteAllText((Join-Path $et 'erreur.txt'), $Erreur, $u) }
    foreach ($f in $Fichiers) {
        $h = [string]$f[1]
        if ($h -notmatch "`t") { $h = "H`trrlog`t6`t" + $h + "`tM`tC`t1`t0`tx`tr`t1" }
        $c = Join-Path $rr $f[0]
        [System.IO.File]::WriteAllText($c, $h + "`nF`tx`t1`tfin`t`t`n", $u)
        [System.IO.File]::SetLastWriteTimeUtc($c, $now.AddSeconds(-$f[2]))
    }
    return $i
}
function Erreur-Ligne { param([double]$Age, [string]$Etape = 'ouverture') return (@('RRERREUR', '1', (Format-EtatDate -Date $now.AddSeconds(-$Age)), '1.10.0', $Etape, 'un message', 'fin') -join "`t") + "`n" }
function Cause { param($I, [string]$V = 'tenu', $L = $null) $script:EtatNoyaux = @{}; return (Get-EtatCause -Instance $I -Verrou $V -Ligne $L -Maintenant $now) }
$vieux = @(, @('rr_a.rrlog', '1.7.1', 100))
Note-Cas 'cause' 'rien a dire' (Cause (Instance-Cause)) 'sans-fichier'
Note-Cas 'cause' 'lien' (Cause (Instance-Cause -Lien 'etat')) 'dossier'
Note-Cas 'cause' 'illisible' (Cause (Instance-Cause) 'illisible') 'illisible'
Note-Cas 'cause' 'erreur du hook' (Cause (Instance-Cause -Erreur (Erreur-Ligne 0))) 'erreur-hook'
Note-Cas 'cause' 'fige' (Cause (Instance-Cause) 'tenu' (Ligne 'en-cours' 121)) 'fige'
Note-Cas 'cause' 'fige en pause' (Cause (Instance-Cause) 'tenu' (Ligne 'en-pause' 3600)) 'fige'
Note-Cas 'cause' 'noyau 1.7.1' (Cause (Instance-Cause -Fichiers $vieux)) 'attend-mission'
Note-Cas 'cause' 'lien avant illisible' (Cause (Instance-Cause -Lien 'etat') 'illisible') 'dossier'
Note-Cas 'cause' 'illisible avant erreur' (Cause (Instance-Cause -Erreur (Erreur-Ligne 0)) 'illisible') 'illisible'
Note-Cas 'cause' 'erreur avant fige' (Cause (Instance-Cause -Erreur (Erreur-Ligne 0)) 'tenu' (Ligne 'en-cours' 500)) 'erreur-hook'
Note-Cas 'cause' 'fige avant attend-mission' (Cause (Instance-Cause -Fichiers $vieux) 'tenu' (Ligne 'en-cours' 500)) 'fige'
Note-Cas 'cause' 'erreur avant attend-mission' (Cause (Instance-Cause -Fichiers $vieux -Erreur (Erreur-Ligne 0))) 'erreur-hook'
Note-Cas 'cause' 'erreur de 180 s' (Cause (Instance-Cause -Erreur (Erreur-Ligne 180))) 'erreur-hook'
Note-Cas 'cause' 'erreur de 181 s' (Cause (Instance-Cause -Erreur (Erreur-Ligne 181))) 'sans-fichier'
Note-Cas 'cause' 'erreur du futur 60 s' (Cause (Instance-Cause -Erreur (Erreur-Ligne -60))) 'erreur-hook'
Note-Cas 'cause' 'erreur du futur 61 s' (Cause (Instance-Cause -Erreur (Erreur-Ligne -61))) 'sans-fichier'
foreach ($etape in 'dossier', 'pause', 'joueurs', 'mission', 'ouverture', 'ecriture', 'fermeture') {
    Note-Cas 'cause' ('etape ' + $etape) (Cause (Instance-Cause -Erreur (Erreur-Ligne 0 $etape))) 'erreur-hook'
}
$bonneE = (Erreur-Ligne 0).TrimEnd("`n").Split([char]9)
foreach ($mod in @(@(0, 'RRETAT'), @(1, '2'), @(2, 'hier'), @(4, 'autre'), @(6, 'fi'))) {
    $l = $bonneE.Clone(); $l[$mod[0]] = $mod[1]
    Note-Cas 'cause' ('erreur hors forme ' + $mod[0]) (Cause (Instance-Cause -Erreur ($l -join "`t"))) 'sans-fichier'
}
Note-Cas 'cause' 'erreur coupee' (Cause (Instance-Cause -Erreur ($bonneE[0..5] -join "`t"))) 'sans-fichier'
Note-Cas 'cause' 'mission-arretee vieille' (Cause (Instance-Cause) 'tenu' (Ligne 'mission-arretee' 500)) 'sans-fichier'
Note-Cas 'cause' 'en cours de 120 s' (Cause (Instance-Cause) 'tenu' (Ligne 'en-cours' 120)) 'sans-fichier'
Note-Cas 'cause' 'noyau 1.9.0' (Cause (Instance-Cause -Fichiers @(, @('rr_a.rrlog', '1.9.0', 1)))) 'attend-mission'
Note-Cas 'cause' 'noyau 1.10.0, compare en version' (Cause (Instance-Cause -Fichiers @(, @('rr_a.rrlog', '1.10.0', 1)))) 'sans-fichier'
Note-Cas 'cause' 'le dernier ecrit est recent' (Cause (Instance-Cause -Fichiers @(@('rr_z.rrlog', '1.7.1', 500), @('rr_a.rrlog', '1.10.0', 10)))) 'sans-fichier'
Note-Cas 'cause' 'le dernier ecrit est ancien' (Cause (Instance-Cause -Fichiers @(@('rr_a.rrlog', '1.10.0', 500), @('rr_z.rrlog', '1.0.0', 10)))) 'attend-mission'
Note-Cas 'cause' 'sans ligne H' (Cause (Instance-Cause -Fichiers @(, @('rr_a.rrlog', "X`ty", 1)))) 'sans-fichier'
Note-Cas 'cause' 'H hors forme' (Cause (Instance-Cause -Fichiers @(, @('rr_a.rrlog', "H`trrlog`t6`tabc`tM", 1)))) 'sans-fichier'
$inst = Instance-Cause -Fichiers $vieux
$script:EtatNoyaux = @{}
$a1 = Get-EtatNoyau -Instance $inst
[System.IO.File]::WriteAllText([System.IO.Path]::Combine($inst, 'Logs', 'ReadyRoom', 'rr_a.rrlog'), "H`trrlog`t6`t1.9.0`tM`n", $u)
Note-Cas 'cause' 'le .rrlog est lu une fois par passage' ($a1 + ' ' + (Get-EtatNoyau -Instance $inst)) '1.7.1 1.7.1'
$jc = ConvertTo-EtatInstancesJson -Releve @(
    [pscustomobject]@{ Cle = 'a'; Nom = $null; Etat = 'inconnu'; Depuis = $null; Mission = $null; Joueurs = $null; Cause = 'fige' },
    [pscustomobject]@{ Cle = 'b'; Nom = $null; Etat = 'en-cours'; Depuis = $null; Mission = $null; Joueurs = $null; Cause = 'fige' })
Note-Cas 'cause' 'la cle seulement pour inconnu' $jc '[{"cle":"a","nom":null,"etat":"inconnu","depuis":null,"mission":null,"joueurs":null,"cause":"fige","agent_service":null,"agent_pose":null,"agent_attend":null},{"cle":"b","nom":null,"etat":"en-cours","depuis":null,"mission":null,"joueurs":null,"agent_service":null,"agent_pose":null,"agent_attend":null}]'
$script:EtatRelectureMs = 100

# ---- la version de l'agent, instance par instance (1.11.0)
$script:EtatRelectureMs = 1
$t0 = $now          # la pose du noyau 1.10.0
function Instance-Version {
    # une instance neuve : le chargeur et le noyau poses ($Pose ; '' : sans noyau), api.txt ($Api : version, age en s apres la pose, ou un texte), le .rrlog ($Log : version, age apres la pose, partie)
    param([string]$Pose = '1.10.0', $Api = $null, $Log = $null, [string]$ApiTexte = '')
    $script:n++
    $i = Join-Path $Dossier ('version' + $script:n)
    $h = [System.IO.Path]::Combine($i, 'Scripts', 'Hooks')
    $s = [System.IO.Path]::Combine($i, 'Scripts', 'ReadyRoom')
    $rr = [System.IO.Path]::Combine($i, 'Logs', 'ReadyRoom')
    foreach ($d in $h, $s, (Join-Path $rr 'etat')) { $null = [System.IO.Directory]::CreateDirectory($d) }
    [System.IO.File]::WriteAllText((Join-Path $h 'readyroom_agent.lua'), "local RR_CHARGEUR = `"1`"`n", $u)
    if ($Pose.Length -gt 0) {
        $noyau = Join-Path $s 'readyroom_agent_noyau.lua'
        [System.IO.File]::WriteAllText($noyau, "local RR_VERSION = `"$Pose`"`n", $u)
        [System.IO.File]::SetLastWriteTimeUtc($noyau, $t0)
    }
    if ($null -ne $Api) { [System.IO.File]::WriteAllText((Join-Path $rr 'etat/api.txt'), (@('RRAPI', '1', (Format-EtatDate -Date $t0.AddSeconds($Api[1])), $Api[0], 'Sim=1', 'fin') -join "`t") + "`n", $u) }
    if ($ApiTexte.Length -gt 0) { [System.IO.File]::WriteAllText((Join-Path $rr 'etat/api.txt'), $ApiTexte, $u) }
    if ($null -ne $Log) {
        $l = @('H', 'rrlog', '6', $Log[0], 'M', 'C', '1985-06-15', '0', (Format-EtatDate -Date $t0.AddSeconds($Log[1])), 'r', [string]$Log[2]) -join "`t"
        [System.IO.File]::WriteAllText((Join-Path $rr 'rr_a.rrlog'), $l + "`n", $u)
    }
    return $i
}
function Versions {
    param($I, [string]$Etat = 'en-cours', [string]$V = 'tenu', [double]$A = 3600)
    $script:EtatNoyaux = @{}
    $r = Get-EtatVersions -Instance $I -Etat $Etat -Verrou $V -Maintenant $t0.AddSeconds($A)
    return (@($r.Service, $r.Pose, $r.Attend) | ForEach-Object { if ($null -eq $_) { '-' } else { [string]$_ } }) -join ' '
}
foreach ($v in '1.9.0', '1.7.1', '1.6.0', '1.4.2') {
    Note-Cas 'versions' ($v + ' en service, 1.10.0 posee') (Versions (Instance-Version -Log @($v, -600, 1))) ($v + ' 1.10.0 mission')
}
Note-Cas 'versions' '1.10.0 posee et en service' (Versions (Instance-Version -Api @('1.10.0', 60) -Log @('1.9.0', -600, 1))) '1.10.0 1.10.0 -'
foreach ($e in 'en-pause', 'mission-arretee') { Note-Cas 'versions' $e (Versions (Instance-Version -Log @('1.9.0', -600, 1)) $e) '1.9.0 1.10.0 mission' }
Note-Cas 'versions' 'DCS arrete' (Versions (Instance-Version -Api @('1.9.0', -600) -Log @('1.9.0', -600, 1)) 'dcs-arrete' 'libre') '- 1.10.0 demarrage'
Note-Cas 'versions' 'DCS arrete, a jour' (Versions (Instance-Version -Api @('1.10.0', 60)) 'dcs-arrete' 'libre') '- 1.10.0 demarrage'
Note-Cas 'versions' 'DCS arrete, noyau illisible' (Versions (Instance-Version -Pose '') 'dcs-arrete' 'libre') '- - -'
Note-Cas 'versions' 'inconnu, DCS tourne' (Versions (Instance-Version -Log @('1.9.0', -600, 1)) 'inconnu' 'tenu') '1.9.0 1.10.0 mission'
Note-Cas 'versions' 'on ne sait pas si DCS tourne' (Versions (Instance-Version -Log @('1.9.0', -600, 1)) 'inconnu' 'illisible') '- 1.10.0 -'
Note-Cas 'versions' 'aucune source' (Versions (Instance-Version)) '- 1.10.0 -'
Note-Cas 'versions' 'noyau illisible' (Versions (Instance-Version -Pose '' -Log @('1.9.0', -600, 1))) '1.9.0 - -'
Note-Cas 'versions' 'echec : la mission a commence 61 s apres la pose' (Versions (Instance-Version -Log @('1.9.0', 61, 1))) '1.9.0 1.10.0 echec'
Note-Cas 'versions' 'a 60 s : mission' (Versions (Instance-Version -Log @('1.9.0', 60, 1))) '1.9.0 1.10.0 mission'
Note-Cas 'versions' 'echec par api.txt' (Versions (Instance-Version -Api @('1.9.0', 300))) '1.9.0 1.10.0 echec'
Note-Cas 'versions' 'une partie coupee apres la pose : pas un debut de mission' (Versions (Instance-Version -Log @('1.9.0', 300, 2))) '1.9.0 1.10.0 mission'
Note-Cas 'versions' 'api.txt plus recent que le .rrlog' (Versions (Instance-Version -Api @('1.10.0', 400) -Log @('1.9.0', 300, 1))) '1.10.0 1.10.0 -'
Note-Cas 'versions' 'le .rrlog plus recent que api.txt' (Versions (Instance-Version -Api @('1.10.0', -900) -Log @('1.9.0', -600, 1))) '1.9.0 1.10.0 mission'
Note-Cas 'versions' 'api.txt illisible : le .rrlog' (Versions (Instance-Version -ApiTexte "RRAPI`t1`tx" -Log @('1.9.0', -600, 1))) '1.9.0 1.10.0 mission'
Note-Cas 'versions' '.rrlog illisible : api.txt' (Versions (Instance-Version -Api @('1.10.0', 60) -Log @('abc', -600, 1))) '1.10.0 1.10.0 -'
Note-Cas 'versions' 'une source du futur est ignoree' (Versions (Instance-Version -Api @('1.9.0', 7200) -Log @('1.10.0', 60, 1))) '1.10.0 1.10.0 -'
$vraie = ${function:Read-EtatPose}
function Read-EtatPose { param([string]$Instance) return [pscustomobject]@{ Version = '1.10.0'; Instant = $null } }
Note-Cas 'versions' 'instant de la pose inconnu : mission' (Versions (Instance-Version -Log @('1.9.0', 300, 1))) '1.9.0 1.10.0 mission'
${function:Read-EtatPose} = $vraie
$iv = Instance-Version -Log @('1.9.0', -600, 1)
$s = [System.IO.Path]::Combine($iv, 'Scripts', 'ReadyRoom')
Move-Item -LiteralPath $s -Destination ($s + '.vrai')
$null = New-Item -ItemType SymbolicLink -Path $s -Target ($s + '.vrai')
Note-Cas 'versions' 'noyau derriere un lien : pas lu' (Versions $iv) '1.9.0 - -'
$jv = ConvertTo-EtatInstancesJson -Releve @([pscustomobject]@{ Cle = 'a'; Nom = $null; Etat = 'en-cours'; Depuis = $null; Mission = $null; Joueurs = $null; AgentService = '1.9.0'; AgentPose = '1.10.0'; AgentAttend = 'mission' })
Note-Cas 'versions' 'les trois cles' $jv '[{"cle":"a","nom":null,"etat":"en-cours","depuis":null,"mission":null,"joueurs":null,"agent_service":"1.9.0","agent_pose":"1.10.0","agent_attend":"mission"}]'
$script:EtatRelectureMs = 100

# ---- le nom : rien du calque ne reste
$inst = Join-Path $Dossier 'inst'
$null = [System.IO.Directory]::CreateDirectory((Join-Path $inst 'Config'))
[System.IO.File]::WriteAllText((Join-Path $inst 'Config/serverSettings.lua'), "cfg = {`n [`"password`"] = `"secret`",`n [`"name`"] = `"Mon serveur`",`n}`n")
Note-Cas 'noms' 'nom' (Get-EtatNom -Instance $inst) 'Mon serveur'
Note-Cas 'noms' 'absent' ($null -eq (Get-EtatNom -Instance (Join-Path $Dossier 'rien'))) $true
Note-Cas 'noms' 'pas de fonction du calque' ([bool](Get-Command Get-CalqueNomServeurDcs -ErrorAction SilentlyContinue)) $false
Note-Cas 'noms' 'pas de variable du calque' @(Get-Variable -Scope Script -Name 'Calque*' -ErrorAction SilentlyContinue).Count 0

# ---- E6, les vraies constantes, horloge doublee
$script:appels = New-Object System.Collections.ArrayList
$script:joueurs = 1
function Invoke-OrdresRequete {
    param($Methode, $Adresse, $Cfg, $Version, $Json, $DelaiS, [switch]$LireCorps, $Entetes)
    $null = $script:appels.Add($DelaiS)
    return [pscustomobject]@{ Code = 200; Octets = [System.Text.Encoding]::UTF8.GetBytes('{"id":"n' + $script:appels.Count + '"}'); Erreur = '' }
}
function Get-EtatReleve { param($Cfg) return @([pscustomobject]@{ Cle = 'a'; Nom = $null; Etat = 'en-cours'; Depuis = $null; Mission = $null; Joueurs = $script:joueurs }) }
$script:EtatCfg = [pscustomobject]@{ Adresse = 'https://x.exemple/api/agent/rrlog' }
function Au { param([double]$S) $script:Debut = [pscustomobject]@{ Elapsed = [pscustomobject]@{ TotalSeconds = $S } } }
foreach ($c in @(@(0, 10), @(255, 10), @(258, 7), @(262, 3), @(262.5, 0), @(264.9, 0), @(266, 0), @(289, 0))) {
    $script:appels.Clear(); $script:joueurs++
    Au $c[0]
    $null = Invoke-EtatCanal
    $obtenu = 0
    if ($script:appels.Count -gt 0) { $obtenu = $script:appels[0] }
    Note-Cas 'bornes' ('POST a ' + $c[0] + ' s') $obtenu $c[1]
}
$script:appels.Clear(); Au 100
$a = Invoke-EtatCanal
$b = Invoke-EtatCanal
Note-Cas 'bornes' 'un seul POST pour un etat' $script:appels.Count 1
Note-Cas 'bornes' 'en-tete quand rien ne change' $b['X-RR-Agent-Etat'] 'n1'
Au 264
$c2 = Invoke-EtatCanal
Note-Cas 'bornes' 'en-tete a 264 s' $c2['X-RR-Agent-Etat'] 'n1'
Au 266
Note-Cas 'bornes' 'rien a 266 s' ($null -eq (Invoke-EtatCanal)) $true
Note-Cas 'bornes' 'delai du depart' $script:EtatDelaiPostS 10

[System.IO.File]::WriteAllText((Join-Path $Dossier 'resultat.json'), (ConvertTo-Json -InputObject $res -Depth 5))
