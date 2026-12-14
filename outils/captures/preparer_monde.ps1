# Prepare, sur la machine Windows de l'action, le « monde » des captures de l'assistant :
#  - le paquet de remise (git archive de la tete) pose en C:\ReadyRoom-Agent-RRA-V1.0.0 ; dans SA COPIE de assistant\noyau.ps1,
#    la zone PLATEFORME est remplacee par banc\assistant\doublures.ps1 et la sonde reseau par doublure_sonde.ps1 (comme le banc) ;
#  - un faux profil « DCS-SERVER\dcs » avec une instance DCS.server en ordre, la tache, la configuration, l'extinction.
# Usage : powershell.exe -NoProfile -File preparer_monde.ps1 -Depot <depot> -Paquet <dossier> -Monde <dossier>
param([string]$Depot, [string]$Paquet = 'C:\ReadyRoom-Agent-RRA-V1.0.0', [string]$Monde = 'C:\ReadyRoom-Captures')
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$utf8bom = New-Object System.Text.UTF8Encoding($true)
$compte = 'DCS-SERVER\dcs'
$adresse = 'https://readyroom.example.org/api/agent/rrlog'

foreach ($d in @($Paquet, $Monde)) { if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force } }
New-Item -ItemType Directory -Force -Path $Paquet, $Monde | Out-Null

# 1. le paquet de remise
$zip = Join-Path $Monde 'paquet.zip'
& git -C $Depot archive --format=zip -o $zip HEAD
if ($LASTEXITCODE -ne 0) { throw 'git archive a echoue' }
Expand-Archive -LiteralPath $zip -DestinationPath $Paquet -Force
Remove-Item -LiteralPath $zip

# 2. la copie de noyau.ps1 du faux paquet : zone PLATEFORME doublee, sonde doublee
$noyau = Join-Path $Paquet 'assistant\noyau.ps1'
$t = [System.IO.File]::ReadAllText($noyau, $utf8)
$i = $t.IndexOf('#region PLATEFORME')
$j = $t.IndexOf('#endregion PLATEFORME')
if (($i -lt 0) -or ($j -lt $i)) { throw 'zone PLATEFORME introuvable' }
$doubles = [System.IO.File]::ReadAllText((Join-Path $Depot 'banc\assistant\doublures.ps1'), $utf8)
$sonde = [System.IO.File]::ReadAllText((Join-Path $PSScriptRoot 'doublure_sonde.ps1'), $utf8)
$t = $t.Substring(0, $i) + $doubles + "`r`n" + $t.Substring($j) + "`r`n" + $sonde
[System.IO.File]::WriteAllText($noyau, $t, $utf8bom)

# 3. le faux profil, l'instance, les enregistrements
$profil = Join-Path $Monde 'profil'
$inst = Join-Path $profil 'Saved Games\DCS.server'
$rr = Join-Path $inst 'Logs\ReadyRoom'
$hooks = Join-Path $inst 'Scripts\Hooks'
New-Item -ItemType Directory -Force -Path (Join-Path $inst 'Config'), $rr, $hooks | Out-Null
Copy-Item -LiteralPath (Join-Path $Paquet 'readyroom_agent.lua') -Destination (Join-Path $hooks 'readyroom_agent.lua')
$agentDir = Join-Path $inst 'Scripts\ReadyRoom'
New-Item -ItemType Directory -Force -Path $agentDir | Out-Null
foreach ($f in 'readyroom_agent_noyau.lua', 'readyroom_agent_reglages.lua') { Copy-Item -LiteralPath (Join-Path $Paquet $f) -Destination (Join-Path $agentDir $f) }
$corps = [byte[]](0x48, 0x0A)
for ($k = 1; $k -le 45; $k++) {
    $nom = 'mission_{0:D2}.rrlog' -f $k
    [System.IO.File]::WriteAllBytes((Join-Path $rr $nom), $corps)
    $marque = 'envoye'
    if ($k -gt 42) { $marque = 'sansjoueur' }
    [System.IO.File]::WriteAllText((Join-Path $rr ($nom + '.' + $marque)), "2026-12-01T20:00:00Z 201`n", $utf8)
}

# 4. la configuration de l'envoi (le jeton ne s'affiche jamais), l'extinction, la tache
$cfg = @{ adresse = $adresse; jeton = 'JETON-FICTIF-DES-CAPTURES'; dossier = $rr }
[System.IO.File]::WriteAllText((Join-Path $Paquet 'envoi\readyroom_envoi.json'), (ConvertTo-Json -InputObject $cfg), $utf8)
# 1.3.0 : le 7e voyant (mise a jour) lit maj\etat.json : un appel recent qui dit « a jour » (rien de reel n'est appele)
$majDossier = Join-Path $Paquet 'maj'
New-Item -ItemType Directory -Force -Path $majDossier | Out-Null
$majVersion = [string](ConvertFrom-Json -InputObject ([System.IO.File]::ReadAllText((Join-Path $Paquet 'maj.json'), $utf8))).version
$majEtat = [ordered]@{ etat = 'a-jour'; code = ''; detail = ''; heure = ''; dernier_appel = [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
    appel = 'ok'; designee_version = $majVersion; designee_sha256 = ''; designee_mode = ''; designee_maintenant = $false; chargeur_en_attente = $false; heure_install = '' }
[System.IO.File]::WriteAllText((Join-Path $majDossier 'etat.json'), (ConvertTo-Json -InputObject $majEtat -Compress), $utf8)
$ctrl = Join-Path $Monde 'ctrl'
New-Item -ItemType Directory -Force -Path (Join-Path $ctrl 'GroupPolicy') | Out-Null
$ini = Join-Path $ctrl 'GroupPolicy\psscripts.ini'
$script = Join-Path $Paquet 'envoi\readyroom_envoi.ps1'
$txt = "`r`n[Shutdown]`r`n0CmdLine=" + $script + "`r`n0Parameters=-Mode extinction`r`n"
[System.IO.File]::WriteAllText($ini, $txt, (New-Object System.Text.UnicodeEncoding($false, $true)))
function Get-Epoque { param([int]$H, [int]$M) return [DateTimeOffset]::new(2026, 12, 2, $H, $M, 0, [TimeSpan]::Zero).ToUnixTimeSeconds() }
$etatMonde = [ordered]@{
    identite = $compte; profil = $profil; saved_games_brut = $null; processus = @(); psscripts = $ini
    tache = [ordered]@{
        Lisible = $true; Existe = $true; Etat = 'Ready'; Compte = $compte; Connexion = 'S4U'; Execute = 'powershell.exe'
        Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $script + '"'; DernierResultat = 0
        DernierLancement = (Get-Epoque 2 45); ProchainLancement = (Get-Epoque 3 0)
    }
    machine = [ordered]@{ Machine = 'DCS-SERVER'; Windows = 'Windows Server'; PowerShell = '5.1'; Politiques = @() }
    passe_lignes = @(); journal_passe = (Join-Path $Paquet 'envoi\readyroom_envoi.log')
}
[System.IO.File]::WriteAllText((Join-Path $ctrl 'monde.json'), (ConvertTo-Json -InputObject $etatMonde -Depth 6), $utf8)
Write-Output ('monde pret : ' + $Paquet)
