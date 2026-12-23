# Banc de l'etat du serveur : les fonctions de readyroom_etat.ps1 jouees seules (horloge et appels doubles). Usage :
#   pwsh -NoProfile -File essai_etat.ps1 <racine du depot> <dossier temporaire>
# Ecrit <dossier>/resultat.json : { <groupe>: { total, ecarts } }.
param([string]$Racine, [string]$Dossier)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

# les fonctions du script d'envoi et du module de la mise a jour dont le module se sert
foreach ($paire in @(@('readyroom_envoi.ps1', @('Get-ErreurInterne', 'Test-ViolationPartage', 'Test-LienOuJonction')), @('readyroom_maj.ps1', @('Test-EtatLien')))) {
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
Note-Cas 'json' 'forme' $j ('[{"cle":"DCS.a","nom":"a\"b\\c' + [char]0xE9 + '","etat":"inconnu","depuis":null,"mission":null,"joueurs":null}]')
Note-Cas 'json' 'vide' (ConvertTo-EtatInstancesJson -Releve @()) '[]'
Note-Cas 'json' 'substitution non coupee' (Limit-EtatTexte -Texte (('x' * 99) + [char]0xD83D + [char]0xDE00)).Length 99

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
