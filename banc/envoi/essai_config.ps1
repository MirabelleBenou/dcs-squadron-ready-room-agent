# Banc de l'envoi : extrait Get-ConfigurationEnvoi d'un script (analyse syntaxique, sans le lancer), la charge, et la joue
# sur une liste de fichiers de configuration. Usage :
#   pwsh -NoProfile -File essai_config.ps1 <script.ps1> <liste.json> <sortie.json>
# liste.json : [ "<chemin de config>", ... ] ; sortie : [ { "chemin": ..., "ok": true|false, "message": "..." }, ... ]
param([string]$Script, [string]$Liste, [string]$Sortie)
$jetons = $null; $erreurs = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref]$jetons, [ref]$erreurs)
$f = $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $args[0].Name -eq 'Get-ConfigurationEnvoi' }, $true)[0]
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('cfgfn_' + [guid]::NewGuid().ToString('N') + '.ps1')
Set-Content -LiteralPath $tmp -Value $f.Extent.Text -Encoding UTF8
. $tmp
Remove-Item -LiteralPath $tmp
$res = @()
foreach ($c in (Get-Content -LiteralPath $Liste -Raw | ConvertFrom-Json)) {
    try {
        $o = Get-ConfigurationEnvoi -Chemin $c
        $res += [pscustomobject]@{ chemin = $c; ok = $true; message = ''; purge = $o.PurgeJours; stable = $o.StableMin; borne = $o.BorneS; sg = $o.SavedGames; adresse = $o.Adresse; bgActif = $o.BgActif; bgDossier = $o.BgDossier; bgCoalition = $o.BgCoalition; bgPsql = $o.BgPsql; ordres = $o.Ordres; etat = $o.Etat; pilotage = $o.PilotageServeur }
    }
    catch { $res += [pscustomobject]@{ chemin = $c; ok = $false; message = $_.Exception.Message } }
}
ConvertTo-Json -InputObject @($res) -Depth 4 | Set-Content -LiteralPath $Sortie -Encoding UTF8
