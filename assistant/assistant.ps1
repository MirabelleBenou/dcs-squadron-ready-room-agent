<#
assistant.ps1 -- assistant de l'agent Ready Room -- v1.0.0 -- 2 décembre 2026
La fenetre (WinForms de Windows PowerShell 5.1) : une COUCHE MINCE. Aucune regle de detection, d'etat, d'installation, de
sonde, de passe, de desinstallation ni de diagnostic n'est ecrite ici : tout est dans noyau.ps1, que ce fichier charge et dont
il affiche ce qu'il rend. Les textes sont dans textes.ps1.

Lancement : double-clic sur ReadyRoom_Assistant.cmd (a la racine du paquet). Le script se relance lui-meme en administrateur.

  -Diagnostic    imprime le diagnostic (sans fenetre, sans elevation) et rend 0.
  -Langue        fr ou en : force la langue (par defaut, celle de l'interface de Windows).
  -Compte, -Eleve   pour son propre usage : le relancement eleve recoit le compte de la session d'origine.

Fichier en UTF-8 avec BOM (Windows PowerShell 5.1 lit un fichier sans BOM dans la page de code du systeme).
#>
[CmdletBinding()]
param(
    [switch]$Diagnostic,
    [ValidateSet('fr', 'en')]
    [string]$Langue,
    [string]$Compte,
    [switch]$Eleve
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$DossierAssistant = $PSScriptRoot
if ([string]::IsNullOrEmpty($DossierAssistant)) { $DossierAssistant = Split-Path -Parent $MyInvocation.MyCommand.Path }
$DossierPaquet = Split-Path -Parent $DossierAssistant
$LangueDemandee = ''
if ($PSBoundParameters.ContainsKey('Langue')) { $LangueDemandee = $Langue }

. (Join-Path $DossierAssistant 'textes.ps1')
. (Join-Path $DossierAssistant 'noyau.ps1')

# ------------------------------------------------------------------ -Diagnostic : le texte, sans fenetre
if ($Diagnostic) {
    try {
        $cpt = $Compte
        if ([string]::IsNullOrEmpty($cpt)) { $cpt = Get-IdentiteSession }
        $ctx = New-Contexte -Paquet $DossierPaquet -Compte $cpt -Langue $LangueDemandee
        Write-Output (Get-Diagnostic -Ctx $ctx -Instance $null)
        exit 0
    }
    catch {
        [Console]::Error.WriteLine('assistant : ' + $_.Exception.Message)
        exit 1
    }
}

# ------------------------------------------------------------------ sans -Eleve (le double-clic) : le compte, l'ecriture, l'elevation
if (-not $Eleve) {
    $ctx = $null
    try {
        $ctx = New-Contexte -Paquet $DossierPaquet -Compte (Get-IdentiteSession) -Langue $LangueDemandee
    }
    catch {
        Write-Host ('assistant : ' + $_.Exception.Message)
        exit 1
    }
    if (-not (Test-EcritureDossier -Dossier $DossierPaquet)) {
        Write-Host (Get-Texte $ctx 'ui_pas_ecriture')
        exit 1
    }
    $ligne = '-NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "' + $PSCommandPath + '" -Eleve -Compte "' + $ctx.Compte + '" -Langue ' + $ctx.Langue
    try { Start-Process -FilePath 'powershell.exe' -ArgumentList $ligne -Verb RunAs -WindowStyle Hidden }
    catch {
        Write-Host (Get-Texte $ctx 'ui_uac_refuse')
        exit 1
    }
    exit 0
}

# ------------------------------------------------------------------ la fenetre : tout ce qui touche WinForms est dans des fonctions
# (le corps d'une fonction ne se compile qu'a son premier appel : le mode -Diagnostic ne charge jamais System.Windows.Forms
# ni System.Drawing)

function Wait-Court {
    # dans la fenetre, une attente laisse vivre l'interface (la passe peut durer jusqu'a 90 s)
    param([int]$Ms)
    $fin = [DateTime]::UtcNow.AddMilliseconds($Ms)
    while ([DateTime]::UtcNow -lt $fin) {
        [System.Windows.Forms.Application]::DoEvents()
        Start-Sleep -Milliseconds 40
    }
}

function T {
    param([string]$Cle, [object[]]$Valeurs)
    return (Get-Texte $script:Ctx $Cle $Valeurs)
}

function New-Etiquette {
    param([string]$Texte, [int]$X, [int]$Y, [int]$L, [int]$H, [bool]$Gras)
    $e = New-Object System.Windows.Forms.Label
    $e.Text = $Texte
    $e.Location = New-Object System.Drawing.Point($X, $Y)
    $e.Size = New-Object System.Drawing.Size($L, $H)
    $e.AutoSize = $false
    $e.AutoEllipsis = $true
    if ($Gras) { $e.Font = New-Object System.Drawing.Font($script:Form.Font, [System.Drawing.FontStyle]::Bold) }
    $script:Form.Controls.Add($e)
    return $e
}

function New-Bouton {
    param([string]$Cle, [int]$X, [int]$L, [bool]$Gras)
    $b = New-Object System.Windows.Forms.Button
    $b.Text = (T $Cle)
    $b.Location = New-Object System.Drawing.Point($X, 536)
    $b.Size = New-Object System.Drawing.Size($L, 32)
    if ($Gras) { $b.Font = New-Object System.Drawing.Font($script:Form.Font, [System.Drawing.FontStyle]::Bold) }
    $script:Form.Controls.Add($b)
    $script:Boutons += $b
    return $b
}
# ------------------------------------------------------------------ ce que la fenetre fait : afficher ce que le noyau rend
function Update-Fenetre {
    $choisi = ''
    if ($null -ne $script:Instance) { $choisi = $script:Instance.Nom }
    $sit = Get-Situation -Ctx $script:Ctx
    $script:Instances = @($sit.Instances)
    $script:Instance = $null
    $script:ListeInstances.Items.Clear()
    foreach ($i in $script:Instances) {
        [void]$script:ListeInstances.Items.Add($i.Nom)
        if ($i.Nom -eq $choisi) { $script:Instance = $i }
    }
    if (($null -eq $script:Instance) -and ($null -ne $sit.Proposee)) { $script:Instance = $sit.Proposee }
    $script:EnMajListe = $true
    if ($null -ne $script:Instance) { $script:ListeInstances.SelectedItem = $script:Instance.Nom }
    $script:EnMajListe = $false
    $aucune = ($null -eq $script:Instance)
    $script:ListeInstances.Enabled = (-not $aucune)
    foreach ($b in @($script:BtnInstaller, $script:BtnTester, $script:BtnPasse, $script:BtnDesinstaller)) { $b.Enabled = ((-not $aucune) -and (-not $script:EnGeste)) }

    $etats = @(Get-Etats -Ctx $script:Ctx -Instance $script:Instance)
    for ($k = 0; $k -lt 6; $k++) {
        $e = $etats[$k]
        $script:Voyants[$k].ForeColor = $script:Couleurs[$e.Couleur]
        $script:TitresEtat[$k].Text = (T $e.Cle) + ' : ' + $e.Titre
        $script:DetailsEtat[$k].Text = $e.Detail
        $script:Info.SetToolTip($script:DetailsEtat[$k], ($e.Detail + "`r`n" + (@($e.Faits) -join "`r`n")))
        $script:Info.SetToolTip($script:TitresEtat[$k], ($e.Detail + "`r`n" + (@($e.Faits) -join "`r`n")))
    }
    if ($script:ChampAdresse.Text.Length -eq 0) { $script:ChampAdresse.Text = (Get-AdresseEnPlace -Ctx $script:Ctx) }
    return $sit
}

function Show-Lignes {
    param($Lignes)
    $script:Resultat.Text = (@($Lignes) -join "`r`n")
    $script:Resultat.SelectionStart = 0
    $script:Resultat.ScrollToCaret()
}

function Invoke-Geste {
    param([scriptblock]$Action)
    if ($script:EnGeste) { return }
    $script:EnGeste = $true
    foreach ($b in $script:Boutons) { $b.Enabled = $false }
    $script:Form.Cursor = [System.Windows.Forms.Cursors]::WaitCursor
    $script:Resultat.Text = (T 'ui_attente')
    $script:Form.Refresh()
    try { & $Action }
    catch { Show-Lignes @((T 'ui_erreur' @((Get-ErreurInterne -Ex $_.Exception).Message))) }
    finally {
        $script:EnGeste = $false
        $script:Form.Cursor = [System.Windows.Forms.Cursors]::Default
        foreach ($b in $script:Boutons) { $b.Enabled = $true }
        if ($null -eq $script:Instance) { foreach ($b in @($script:BtnInstaller, $script:BtnTester, $script:BtnPasse, $script:BtnDesinstaller)) { $b.Enabled = $false } }
    }
}

function Show-DialogueDesinstaller {
    # la confirmation : quatre cases (les deux premieres cochees) ; rend leurs valeurs, ou $null si on annule
    $d = New-Object System.Windows.Forms.Form
    $d.Text = (T 'desinstaller')
    $d.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $d.MaximizeBox = $false
    $d.MinimizeBox = $false
    $d.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterParent
    $d.Font = $script:Form.Font
    $d.ClientSize = New-Object System.Drawing.Size(520, 220)
    $q = New-Object System.Windows.Forms.Label
    $q.Text = (T 'ui_desinst_question')
    $q.Location = New-Object System.Drawing.Point(14, 12)
    $q.Size = New-Object System.Drawing.Size(490, 22)
    $d.Controls.Add($q)
    $cases = @()
    $defs = @(@('ui_desinst_tache', $true), @('ui_desinst_agent', $true), @('ui_desinst_config', $false), @('ui_desinst_rrlog', $false))
    for ($i = 0; $i -lt 4; $i++) {
        $c = New-Object System.Windows.Forms.CheckBox
        $c.Text = (T $defs[$i][0])
        $c.Checked = [bool]$defs[$i][1]
        $c.AutoSize = $false
        $c.Size = New-Object System.Drawing.Size(490, 24)
        $c.Location = New-Object System.Drawing.Point(14, (42 + ($i * 30)))
        $d.Controls.Add($c)
        $cases += $c
    }
    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = (T 'ui_ok')
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $ok.Location = New-Object System.Drawing.Point(320, 176)
    $d.Controls.Add($ok)
    $non = New-Object System.Windows.Forms.Button
    $non.Text = (T 'ui_annuler')
    $non.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $non.Location = New-Object System.Drawing.Point(420, 176)
    $d.Controls.Add($non)
    $d.AcceptButton = $ok
    $d.CancelButton = $non
    $r = $d.ShowDialog($script:Form)
    $res = $null
    if ($r -eq [System.Windows.Forms.DialogResult]::OK) {
        $res = @{ Tache = $cases[0].Checked; Agent = $cases[1].Checked; Config = $cases[2].Checked; Enregistrements = $cases[3].Checked }
    }
    $d.Dispose()
    return $res
}

function Show-Fenetre {
    if ([string]::IsNullOrEmpty($Compte)) {
        Add-Type -AssemblyName System.Windows.Forms
        [void][System.Windows.Forms.MessageBox]::Show((Get-Texte (New-Contexte -Paquet $DossierPaquet -Compte '' -Langue $LangueDemandee) 'ui_demarrage_erreur' @('-Compte')), 'Ready Room')
        return 1
    }
    $script:Ctx = New-Contexte -Paquet $DossierPaquet -Compte $Compte -Langue $LangueDemandee
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $script:Couleurs = @{
        'vert'   = [System.Drawing.Color]::FromArgb(46, 160, 67)
        'orange' = [System.Drawing.Color]::FromArgb(230, 140, 0)
        'rouge'  = [System.Drawing.Color]::FromArgb(210, 45, 45)
        'gris'   = [System.Drawing.Color]::FromArgb(140, 140, 140)
    }
    $script:Instances = @()
    $script:Instance = $null
    $script:Boutons = @()
    $script:EnGeste = $false
    $script:EnMajListe = $false

    $script:Form = New-Object System.Windows.Forms.Form
    $script:Form.Text = (T 'titre')
    $script:Form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $script:Form.MaximizeBox = $false
    $script:Form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
    $script:Form.Font = [System.Drawing.SystemFonts]::MessageBoxFont
    $script:Form.ClientSize = New-Object System.Drawing.Size(800, 740)
    $script:Form.AutoScroll = $true
    $script:Info = New-Object System.Windows.Forms.ToolTip

    $titre = New-Etiquette (T 'titre') 14 10 772 24 $true
    $titre.Font = New-Object System.Drawing.Font($script:Form.Font.FontFamily, ($script:Form.Font.Size + 4), [System.Drawing.FontStyle]::Bold)
    $credit = New-Etiquette (T 'credit') 14 34 772 16 $false
    $credit.ForeColor = [System.Drawing.Color]::DimGray

    [void](New-Etiquette (T 'instance') 14 48 120 22 $false)
    $script:ListeInstances = New-Object System.Windows.Forms.ComboBox
    $script:ListeInstances.DropDownStyle = [System.Windows.Forms.ComboBoxStyle]::DropDownList
    $script:ListeInstances.Location = New-Object System.Drawing.Point(140, 45)
    $script:ListeInstances.Size = New-Object System.Drawing.Size(646, 24)
    $script:Form.Controls.Add($script:ListeInstances)

    [void](New-Etiquette ((T 'compte') + ' : ' + $script:Ctx.Compte) 14 76 772 20 $false)
    [void](New-Etiquette ((T 'paquet') + ' : ' + $script:Ctx.Paquet) 14 96 772 20 $false)

    # les six lignes d'etat : voyant, titre, detail
    $script:Voyants = @()
    $script:TitresEtat = @()
    $script:DetailsEtat = @()
    for ($i = 0; $i -lt 6; $i++) {
        $y = 126 + ($i * 46)
        $v = New-Etiquette ([string][char]0x25CF) 14 $y 26 34 $false
        $v.Font = New-Object System.Drawing.Font($script:Form.Font.FontFamily, 18)
        $v.ForeColor = $script:Couleurs['gris']
        $t = New-Etiquette '' 44 $y 742 20 $true
        $d = New-Etiquette '' 44 ($y + 20) 742 24 $false
        $script:Voyants += $v
        $script:TitresEtat += $t
        $script:DetailsEtat += $d
    }

    # le formulaire d'installation
    [void](New-Etiquette (T 'adresse') 14 410 240 22 $false)
    $script:ChampAdresse = New-Object System.Windows.Forms.TextBox
    $script:ChampAdresse.Location = New-Object System.Drawing.Point(260, 407)
    $script:ChampAdresse.Size = New-Object System.Drawing.Size(526, 24)
    $script:Form.Controls.Add($script:ChampAdresse)
    $aideAdresse = New-Etiquette (T 'adresse_aide') 260 432 526 18 $false
    $aideAdresse.ForeColor = [System.Drawing.Color]::DimGray

    [void](New-Etiquette (T 'jeton') 14 456 240 22 $false)
    $script:ChampJeton = New-Object System.Windows.Forms.TextBox
    $script:ChampJeton.Location = New-Object System.Drawing.Point(260, 453)
    $script:ChampJeton.Size = New-Object System.Drawing.Size(526, 24)
    $script:ChampJeton.UseSystemPasswordChar = $true
    $script:Form.Controls.Add($script:ChampJeton)
    $aideJeton = New-Etiquette (T 'jeton_aide') 260 478 526 18 $false
    $aideJeton.ForeColor = [System.Drawing.Color]::DimGray

    $script:CaseAgent = New-Object System.Windows.Forms.CheckBox
    $script:CaseAgent.Text = (T 'case_agent')
    $script:CaseAgent.Checked = $true
    $script:CaseAgent.AutoSize = $true
    $script:CaseAgent.Location = New-Object System.Drawing.Point(260, 504)
    $script:Form.Controls.Add($script:CaseAgent)
    $script:CaseEnvoi = New-Object System.Windows.Forms.CheckBox
    $script:CaseEnvoi.Text = (T 'case_envoi')
    $script:CaseEnvoi.Checked = $true
    $script:CaseEnvoi.AutoSize = $true
    $script:CaseEnvoi.Location = New-Object System.Drawing.Point(460, 504)
    $script:Form.Controls.Add($script:CaseEnvoi)

    # les boutons
    $script:BtnInstaller = New-Bouton 'installer' 14 188 $true
    $script:BtnTester = New-Bouton 'tester' 206 124 $false
    $script:BtnPasse = New-Bouton 'passe' 334 124 $false
    $script:BtnDiagnostic = New-Bouton 'diagnostic' 462 144 $false
    $script:BtnDesinstaller = New-Bouton 'desinstaller' 610 100 $false
    $script:BtnActualiser = New-Bouton 'actualiser' 714 72 $false
    $script:Form.AcceptButton = $script:BtnInstaller

    [void](New-Etiquette (T 'resultat') 14 580 772 20 $true)
    $script:Resultat = New-Object System.Windows.Forms.TextBox
    $script:Resultat.Multiline = $true
    $script:Resultat.ReadOnly = $true
    $script:Resultat.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:Resultat.Location = New-Object System.Drawing.Point(14, 602)
    $script:Resultat.Size = New-Object System.Drawing.Size(772, 126)
    $script:Form.Controls.Add($script:Resultat)

    $script:BtnInstaller.Add_Click({
            Invoke-Geste {
                $r = Invoke-Installation -Ctx $script:Ctx -Instance $script:Instance -Adresse $script:ChampAdresse.Text -Jeton $script:ChampJeton.Text -AvecAgent $script:CaseAgent.Checked -AvecEnvoi $script:CaseEnvoi.Checked
                if ($r.Ok) { $script:ChampJeton.Text = '' }
                [void](Update-Fenetre)
                Show-Lignes $r.Lignes
            }
        })
    $script:BtnTester.Add_Click({
            Invoke-Geste {
                $r = Invoke-TestLiaison -Ctx $script:Ctx
                [void](Update-Fenetre)
                Show-Lignes $r.Lignes
            }
        })
    $script:BtnPasse.Add_Click({
            Invoke-Geste {
                $r = Invoke-PasseEnvoi -Ctx $script:Ctx
                [void](Update-Fenetre)
                Show-Lignes $r.Lignes
            }
        })
    $script:BtnDiagnostic.Add_Click({
            Invoke-Geste {
                $texte = Get-Diagnostic -Ctx $script:Ctx -Instance $script:Instance
                $chemin = Save-Diagnostic -Ctx $script:Ctx -Texte $texte
                Show-Lignes @((T 'ui_diag_ecrit' @($chemin)))
            }
        })
    $script:BtnDesinstaller.Add_Click({
            $choix = Show-DialogueDesinstaller
            if ($null -eq $choix) { return }
            Invoke-Geste {
                $r = Invoke-Desinstallation -Ctx $script:Ctx -Instance $script:Instance -Tache $choix.Tache -Agent $choix.Agent -Config $choix.Config -Enregistrements $choix.Enregistrements
                [void](Update-Fenetre)
                Show-Lignes $r.Lignes
            }
        })
    $script:BtnActualiser.Add_Click({
            Invoke-Geste {
                [void](Update-Fenetre)
                Show-Lignes @()
            }
        })
    $script:EnMajListe = $false
    $script:ListeInstances.Add_SelectedIndexChanged({
            if ($script:EnMajListe) { return }
            $nom = [string]$script:ListeInstances.SelectedItem
            foreach ($i in $script:Instances) { if ($i.Nom -eq $nom) { $script:Instance = $i } }
            Invoke-Geste { [void](Update-Fenetre) }
        })

    # ------------------------------------------------------------------ l'ouverture
    try {
        [void](Update-Fenetre)
        $lignes = @()
        if ($null -eq $script:Instance) { $lignes += (T 'ui_aucune_instance' @($script:Ctx.Compte, (Get-MotsSavedGames -Ctx $script:Ctx)[0])) }
        $refus = Test-DossierPaquetAdmis -Dossier $script:Ctx.Paquet
        if ($null -ne $refus) { $lignes += (T $refus @($script:Ctx.Paquet)) }
        Show-Lignes $lignes
        [void]$script:Form.ShowDialog()
        return 0
    }
    catch {
        [void][System.Windows.Forms.MessageBox]::Show((T 'ui_demarrage_erreur' @((Get-ErreurInterne -Ex $_.Exception).Message)), (T 'titre'))
        return 1
    }
}

exit (Show-Fenetre)
