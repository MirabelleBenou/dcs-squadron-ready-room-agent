# Banc de l'assistant : DOUBLURES de la zone PLATEFORME de assistant/noyau.ps1.
# Le banc remplace, dans la copie de noyau.ps1 du faux paquet, tout ce qui est entre '#region PLATEFORME' et '#endregion PLATEFORME'
# par ce fichier. Les doublures lisent l'etat du monde dans le JSON de $env:RR_BANC_MONDE (rien n'est lu ni installe sur la
# machine) et enregistrent leurs appels dans $env:RR_BANC_APPELS (une ligne JSON par appel). Aucune ne touche a Windows.
function Get-BancMonde {
    return (Get-Content -LiteralPath $env:RR_BANC_MONDE -Raw -Encoding UTF8 | ConvertFrom-Json)
}

function Add-BancAppel {
    param([string]$F, $Donnees)
    $ligne = ConvertTo-Json -InputObject @{ f = $F; a = $Donnees } -Depth 6 -Compress
    [System.IO.File]::AppendAllText($env:RR_BANC_APPELS, $ligne + "`n", (New-Object System.Text.UTF8Encoding($false)))
}

function ConvertFrom-BancTemps {
    param($Secondes)
    if ($null -eq $Secondes) { return $null }
    return [DateTimeOffset]::FromUnixTimeSeconds([long]$Secondes).UtcDateTime
}

function Get-IdentiteSession {
    return [string](Get-BancMonde).identite
}

function Get-ProfilDuCompte {
    param([string]$Compte)
    $m = Get-BancMonde
    if ($Compte -eq [string]$m.identite) { return [string]$m.profil }
    return $null
}

function Get-SavedGamesRegistre {
    param([string]$Compte)
    # la doublure de la lecture du registre : la valeur brute du monde (saved_games_brut), $null par defaut
    $m = Get-BancMonde
    $p = $m.PSObject.Properties['saved_games_brut']
    if (($null -eq $p) -or ($null -eq $p.Value)) { return $null }
    if ($Compte -ne [string]$m.identite) { return $null }
    return [string]$p.Value
}

function Get-ProcessusDcs {
    $m = Get-BancMonde
    foreach ($p in @($m.processus)) {
        if ($null -eq $p) { continue }
        [pscustomobject]@{ Nom = [string]$p.Nom; Compte = [string]$p.Compte; DebutUtc = (ConvertFrom-BancTemps $p.Debut) }
    }
}

function Get-TacheEnvoi {
    param([string]$Nom)
    $o = [pscustomobject]@{
        Lisible = $true; Existe = $false; Etat = ''; Compte = ''; Connexion = ''; Execute = ''; Arguments = ''
        DernierResultat = $null; DernierLancementUtc = $null; ProchainLancementUtc = $null
    }
    $t = (Get-BancMonde).tache
    if ($null -eq $t) { return $o }
    if (-not [bool]$t.Lisible) { $o.Lisible = $false; return $o }
    $o.Existe = [bool]$t.Existe
    if (-not $o.Existe) { return $o }
    $o.Etat = [string]$t.Etat
    $o.Compte = [string]$t.Compte
    $o.Connexion = [string]$t.Connexion
    $o.Execute = [string]$t.Execute
    $o.Arguments = [string]$t.Arguments
    if ($null -ne $t.DernierResultat) { $o.DernierResultat = [int64]$t.DernierResultat }
    $o.DernierLancementUtc = ConvertFrom-BancTemps $t.DernierLancement
    $o.ProchainLancementUtc = ConvertFrom-BancTemps $t.ProchainLancement
    return $o
}

function Test-BancMonde {
    param($M, [string]$Cle)
    return ($null -ne $M.PSObject.Properties[$Cle])
}

function Start-TacheEnvoi {
    param([string]$Nom)
    # la doublure du lancement : elle ajoute les lignes du scenario au journal de l'envoi, comme le ferait une vraie passe ; « passe_reelle » : elle lance
    # le vrai script d'envoi du paquet (et, comme le planificateur, ignore le lancement si la tache tourne deja)
    $m = Get-BancMonde
    Add-BancAppel 'Start-TacheEnvoi' @{ Nom = $Nom }
    if (Test-BancMonde $m 'passe_reelle') {
        if ((Get-EtatPlanificateur -Nom $Nom) -eq 'Running') { return }
        $i = New-Object System.Diagnostics.ProcessStartInfo
        $i.FileName = '/bin/sh'
        $i.Arguments = '-c "exec \"' + [string]$m.passe_reelle.pwsh + '\" -NoProfile -NonInteractive -File \"' + [string]$m.passe_reelle.script + '\" > \"' + [string]$m.passe_reelle.sortie + '\" 2>&1"'
        $i.UseShellExecute = $false
        $script:BancPasse = [System.Diagnostics.Process]::Start($i)
        return
    }
    $texte = ''
    foreach ($l in @($m.passe_lignes)) { $texte += [string]$l + "`n" }
    if ($texte.Length -gt 0) { [System.IO.File]::AppendAllText([string]$m.journal_passe, $texte, (New-Object System.Text.UTF8Encoding($false))) }
}

function Get-EtatPlanificateur {
    param([string]$Nom)
    # « tache_occupee » : la tache ne finit jamais ; « passe_reelle » : elle tourne tant qu'un passage tient le verrou ; sinon elle est deja revenue
    $m = Get-BancMonde
    if (Test-BancMonde $m 'tache_occupee') { return 'Running' }
    if (Test-BancMonde $m 'passe_reelle') {
        $v = Get-Variable -Name 'BancPasse' -Scope Script -ErrorAction SilentlyContinue
        if (($null -ne $v) -and (-not $v.Value.HasExited)) { return 'Running' }
        try { (New-Object System.IO.FileStream([string]$m.passe_reelle.verrou, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)).Dispose() }
        catch { return 'Running' }
    }
    return 'Ready'
}

function Get-HeurePoseFichier {
    param([string]$Chemin)
    # sous Linux la date de creation n'est pas reglable : la doublure ne lit que la derniere ecriture
    return (New-Object System.IO.FileInfo($Chemin)).LastWriteTimeUtc
}

function Get-CheminPsscripts {
    $m = Get-BancMonde
    if ($null -eq $m.psscripts) { return $null }
    return [string]$m.psscripts
}

function Get-InfosMachine {
    $m = (Get-BancMonde).machine
    return [pscustomobject]@{ Machine = [string]$m.Machine; Windows = [string]$m.Windows; PowerShell = [string]$m.PowerShell; Politiques = @($m.Politiques | Where-Object { $null -ne $_ }) }
}

function Wait-Court {
    param([int]$Ms)
    if (Test-BancMonde (Get-BancMonde) 'passe_reelle') { [System.Threading.Thread]::Sleep($Ms) }
}

function Get-ReleaseDotNet {
    # la doublure de la lecture du registre : la valeur du monde (dotnet_release), 528040 (4.8) par defaut
    $p = (Get-BancMonde).PSObject.Properties['dotnet_release']
    if (($null -eq $p) -or ($null -eq $p.Value)) { return 528040 }
    return [int]$p.Value
}
