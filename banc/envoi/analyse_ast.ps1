# Banc de l'envoi : analyse syntaxique d'un script PowerShell (PowerShell 7 du banc), rend un JSON.
# Usage : pwsh -NoProfile -File analyse_ast.ps1 <script.ps1> ; ne lance jamais le script analyse.
param([string]$Chemin)
$jetons = $null
$erreurs = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Chemin, [ref]$jetons, [ref]$erreurs)
$tous = $ast.FindAll({ $true }, $true)
$types = @($tous | ForEach-Object { $_.GetType().Name } | Sort-Object -Unique)
$params = @($tous | Where-Object { $_ -is [System.Management.Automation.Language.CommandParameterAst] } | ForEach-Object { $_.ParameterName } | Sort-Object -Unique)
$cmds = @($tous | Where-Object { $_ -is [System.Management.Automation.Language.CommandAst] } | ForEach-Object {
        $n = $_.GetCommandName()
        if ($null -eq $n) { '<dynamique>' } else { $n }
    } | Sort-Object -Unique)
$fonctions = @($tous | Where-Object { $_ -is [System.Management.Automation.Language.FunctionDefinitionAst] } | ForEach-Object { $_.Name } | Sort-Object -Unique)
$kinds = @($jetons | ForEach-Object { $_.Kind.ToString() } | Sort-Object -Unique)
$clean = ($null -ne $ast.PSObject.Properties['CleanBlock']) -and ($null -ne $ast.CleanBlock)
$textes = @{}
foreach ($f in ($tous | Where-Object { $_ -is [System.Management.Automation.Language.FunctionDefinitionAst] })) { $textes[$f.Name] = $f.Extent.Text }
[pscustomobject]@{
    erreurs   = @($erreurs | ForEach-Object { $_.Message })
    types     = $types
    params    = $params
    commandes = $cmds
    fonctions = $fonctions
    jetons    = $kinds
    clean     = $clean
    textes    = $textes
} | ConvertTo-Json -Depth 4 -Compress
