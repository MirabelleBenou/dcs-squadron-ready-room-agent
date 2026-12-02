# Banc de l'assistant : par l'arbre syntaxique, les appels de New-Bouton de assistant.ps1 (la largeur ne doit plus etre une constante).
# Usage : pwsh -NoProfile -File analyse_boutons.ps1 <assistant.ps1> ; ne lance jamais le script analyse.
param([string]$Chemin)
$jetons = $null
$erreurs = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Chemin, [ref]$jetons, [ref]$erreurs)
$appels = @($ast.FindAll({ param($n) ($n -is [System.Management.Automation.Language.CommandAst]) -and ($n.GetCommandName() -eq 'New-Bouton') }, $true))
$res = @()
foreach ($a in $appels) {
    $elts = @($a.CommandElements | Select-Object -Skip 1)
    $entiers = 0
    foreach ($e in $elts) { if (($e -is [System.Management.Automation.Language.ConstantExpressionAst]) -and ($e.Value -is [int])) { $entiers++ } }
    $res += [pscustomobject]@{ arguments = $elts.Count; entiers = $entiers; types = @($elts | ForEach-Object { $_.GetType().Name }) }
}
$def = @($ast.FindAll({ param($n) ($n -is [System.Management.Automation.Language.FunctionDefinitionAst]) -and ($n.Name -eq 'New-Bouton') }, $true))
$params = @()
if ($def.Count -eq 1) { $params = @($def[0].Body.ParamBlock.Parameters | ForEach-Object { $_.Name.VariablePath.UserPath }) }
ConvertTo-Json -InputObject @{ appels = @($res); parametres = $params } -Depth 4 -Compress
