<#
assistant.ps1 -- assistant de l'agent Ready Room -- v1.14.0 -- 31 décembre 2026
La fenetre (WinForms de Windows PowerShell 5.1) : une COUCHE MINCE. Aucune regle de detection, d'etat, d'installation, de
sonde, de passe, de desinstallation ni de diagnostic n'est ecrite ici : tout est dans noyau.ps1, que ce fichier charge et dont
il affiche ce qu'il rend. Les textes sont dans textes.ps1.

Lancement : double-clic sur ReadyRoom_Assistant.cmd (a la racine du paquet). Le script se relance lui-meme en administrateur.

  -Diagnostic    imprime le diagnostic (sans fenetre, sans elevation) et rend 0.
  -Langue        fr ou en : force la langue (par defaut, le dernier choix du selecteur FR / EN de la fenetre, enregistre dans
                 ReadyRoom_Assistant.json a la racine du paquet, sinon la langue de l'interface de Windows).
  -Compte, -Eleve   pour son propre usage : le relancement eleve recoit le compte de la session d'origine.

La marque (insigne, police Oswald) est a cote du script, dans assistant\marque\ : jamais encodee dans un .ps1. Un fichier absent ou une
police refusee ne fait jamais de message : Segoe UI Semibold, ou le bandeau sans image.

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
    param([string]$Texte, [int]$X, [int]$Y, [int]$L, [int]$H, [bool]$Gras, $Parent)
    $e = New-Object System.Windows.Forms.Label
    $e.Text = $Texte
    $e.Location = New-Object System.Drawing.Point($X, $Y)
    $e.Size = New-Object System.Drawing.Size($L, $H)
    $e.AutoSize = $false
    $e.AutoEllipsis = $true
    if ($Gras) { $e.Font = New-Object System.Drawing.Font($script:Form.Font, [System.Drawing.FontStyle]::Bold) }
    if ($null -eq $Parent) { $Parent = $script:Form }
    $Parent.Controls.Add($e)
    return $e
}

function New-Bouton {
    # un bouton d'action ; le principal (Gras) est plein bleu nuit, texte or. Son texte, son fond et son bord sont dessines par
    # Invoke-DessinBouton (active ou non) ; sa position et sa largeur, par Set-PositionBoutons, sur le texte de la langue courante.
    param([string]$Cle, [bool]$Gras)
    $b = New-Object System.Windows.Forms.Button
    $b.Location = New-Object System.Drawing.Point(16, 872)
    $b.Size = New-Object System.Drawing.Size(120, 32)
    $b.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $b.UseVisualStyleBackColor = $false
    $b.FlatAppearance.BorderSize = 0
    if ($Gras) { $b.Font = New-Object System.Drawing.Font($script:Form.Font, [System.Drawing.FontStyle]::Bold) }
    $b.Tag = @{ Principal = $Gras; Survol = $false }
    $b.Add_Paint({ param($s, $e) Invoke-DessinBouton $s $e })
    $b.Add_MouseEnter({ param($s, $e) $s.Tag.Survol = $true; $s.Invalidate() })
    $b.Add_MouseLeave({ param($s, $e) $s.Tag.Survol = $false; $s.Invalidate() })
    $b.Add_GotFocus({ param($s, $e) $s.Invalidate() })
    $b.Add_LostFocus({ param($s, $e) $s.Invalidate() })
    $script:Form.Controls.Add($b)
    Set-CleTexte $b $Cle
    $script:Boutons += $b
    return $b
}

function Invoke-DessinBouton {
    # fond, bord et texte du bouton, dessines par nous : Windows grise le texte d'un bouton desactive sans tenir compte de ForeColor
    param($Ctl, $E)
    $c = $script:Charte
    $d = $Ctl.Tag
    $actif = $Ctl.Enabled
    if ($d.Principal) {
        if ($actif) {
            $fond = $c.Nuit
            if ($d.Survol) { $fond = $c.Nuit2 }
            $trait = $c.Nuit
            $texte = $c.Or
        }
        else { $fond = $c.NuitPale; $trait = $c.NuitPale; $texte = $c.Ivoire }
    }
    else {
        $fond = $c.Blanc
        if ($actif) {
            if ($d.Survol) { $fond = $c.SurvolPale }
            $trait = $c.Nuit
            $texte = $c.Nuit
        }
        else { $trait = $c.GrisBord; $texte = $c.GrisTexte }
    }
    $g = $E.Graphics
    $w = $Ctl.ClientSize.Width
    $h = $Ctl.ClientSize.Height
    $pinceau = New-Object System.Drawing.SolidBrush($fond)
    $g.FillRectangle($pinceau, 0, 0, $w, $h)
    $pinceau.Dispose()
    $stylo = New-Object System.Drawing.Pen($trait, [single]1)
    $g.DrawRectangle($stylo, 0, 0, ($w - 1), ($h - 1))
    $stylo.Dispose()
    if ($actif -and ($d.Survol -or $Ctl.Focused)) {
        $liserePen = New-Object System.Drawing.Pen($c.Or, [single]2)
        $g.DrawRectangle($liserePen, 1, 1, ($w - 3), ($h - 3))
        $liserePen.Dispose()
    }
    $zone = New-Object System.Drawing.Rectangle(2, 0, ($w - 4), $h)
    $format = [System.Windows.Forms.TextFormatFlags]::HorizontalCenter -bor [System.Windows.Forms.TextFormatFlags]::VerticalCenter -bor [System.Windows.Forms.TextFormatFlags]::SingleLine -bor [System.Windows.Forms.TextFormatFlags]::NoPrefix
    [System.Windows.Forms.TextRenderer]::DrawText($g, $Ctl.Text, $Ctl.Font, $zone, $texte, $format)
}

function Get-LargeursBoutons {
    # la largeur de chaque bouton : son texte mesure avec sa police, plus 24 px de marge, au moins 74 px
    $res = @()
    foreach ($b in $script:Boutons) {
        $w = [System.Windows.Forms.TextRenderer]::MeasureText($b.Text, $b.Font).Width + 24
        if ($w -lt 74) { $w = 74 }
        $res += $w
    }
    return @($res)
}

function Get-SommeEntiers {
    param($Valeurs)
    $s = 0
    foreach ($v in $Valeurs) { $s += [int]$v }
    return $s
}

function Set-PositionBoutons {
    # la rangee se place de gauche a droite, 6 px d'ecart ; l'espace restant jusqu'au bord droit (x = 784) se repartit entre les boutons ;
    # recalcul a chaque changement de langue. Trop large : les boutons secondaires descendent d'un demi-point, une fois.
    $dispo = 768
    $ecart = 6
    $n = @($script:Boutons).Count
    foreach ($b in $script:Boutons) { if (-not $b.Tag.Principal) { $b.Font = $script:Form.Font } }
    $largeurs = @(Get-LargeursBoutons)
    $total = (Get-SommeEntiers $largeurs) + ($ecart * ($n - 1))
    if ($total -gt $dispo) {
        $petite = New-Object System.Drawing.Font($script:Form.Font.FontFamily, ($script:Form.Font.SizeInPoints - 0.5))
        foreach ($b in $script:Boutons) { if (-not $b.Tag.Principal) { $b.Font = $petite } }
        $largeurs = @(Get-LargeursBoutons)
        $total = (Get-SommeEntiers $largeurs) + ($ecart * ($n - 1))
    }
    $script:BoutonsTropLarges = ($total -gt $dispo)
    $reste = $dispo - $total
    if ($reste -ge 0) {
        $part = [int][Math]::Floor($reste / $n)
        for ($k = 0; $k -lt $n; $k++) { $largeurs[$k] = $largeurs[$k] + $part }
        $largeurs[$n - 1] = $largeurs[$n - 1] + ($reste - ($part * $n))
    }
    else {
        # garde-fou : rogner la marge de chaque bouton plutot que sortir de la fenetre
        $part = [int][Math]::Ceiling((-$reste) / $n)
        for ($k = 0; $k -lt $n; $k++) { $largeurs[$k] = $largeurs[$k] - $part }
    }
    $x = 16
    for ($k = 0; $k -lt $n; $k++) {
        $b = $script:Boutons[$k]
        $b.Left = $x
        $b.Width = $largeurs[$k]
        $b.Invalidate()
        $x += $largeurs[$k] + $ecart
    }
}

function New-BoutonMaj {
    # un bouton de la rangee « mise a jour » (version 1.3.0), dessine comme les autres boutons d'action ; Set-PositionBoutonsMaj le place
    param([string]$Cle)
    $b = New-Object System.Windows.Forms.Button
    $b.Location = New-Object System.Drawing.Point(16, 692)
    $b.Size = New-Object System.Drawing.Size(120, 32)
    $b.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $b.UseVisualStyleBackColor = $false
    $b.FlatAppearance.BorderSize = 0
    $b.Tag = @{ Principal = $false; Survol = $false }
    $b.Add_Paint({ param($s, $e) Invoke-DessinBouton $s $e })
    $b.Add_MouseEnter({ param($s, $e) $s.Tag.Survol = $true; $s.Invalidate() })
    $b.Add_MouseLeave({ param($s, $e) $s.Tag.Survol = $false; $s.Invalidate() })
    $b.Add_GotFocus({ param($s, $e) $s.Invalidate() })
    $b.Add_LostFocus({ param($s, $e) $s.Invalidate() })
    $script:Form.Controls.Add($b)
    Set-CleTexte $b $Cle
    $script:BoutonsMaj += $b
    return $b
}

function Set-PositionBoutonsMaj {
    # les deux boutons de la mise a jour, cote a cote : le texte mesure, plus 24 px de marge (au moins 74 px), 6 px d'ecart
    $x = 16
    foreach ($b in $script:BoutonsMaj) {
        $w = [System.Windows.Forms.TextRenderer]::MeasureText($b.Text, $b.Font).Width + 24
        if ($w -lt 74) { $w = 74 }
        $b.Left = $x
        $b.Width = $w
        $b.Invalidate()
        $x += $w + 6
    }
    # la mention « decide par la Ready Room » (V5) : dans la meme rangee, a droite du dernier bouton, jusqu'au bord droit (x = 784)
    $script:MentionPilotage.Left = $x + 8
    $script:MentionPilotage.Width = [Math]::Max(60, (784 - $script:MentionPilotage.Left))
}

function Set-EtatBoutonsMaj {
    # « Mettre a jour » : toujours (il dit pourquoi s'il n'y a rien) ; « Revenir » : seulement s'il y a une version precedente gardee
    $libre = (-not $script:EnGeste)
    $script:BtnMettreAJour.Enabled = $libre
    $script:BtnRetour.Enabled = ($libre -and (Test-PrecedenteExiste -Ctx $script:Ctx))
    $script:BtnReglages.Enabled = $libre
}

function Update-ReglagesMajFenetre {
    # le choix local et la case, relus de la configuration (sans declencher leur enregistrement)
    $r = Get-ReglagesMaj -Ctx $script:Ctx
    $script:EnMajReglages = $true
    try {
        $script:ListeMaj.Items.Clear()
        [void]$script:ListeMaj.Items.Add((T 'maj_mode_prevenir'))
        [void]$script:ListeMaj.Items.Add((T 'maj_mode_automatique'))
        if ($r.Mode -eq 'automatique') { $script:ListeMaj.SelectedIndex = 1 } else { $script:ListeMaj.SelectedIndex = 0 }
        $script:CaseMajPilotage.Checked = [bool]$r.Pilotage
        $script:CasePilotageServeur.Checked = [bool]$r.PilotageServeur
        $script:CaseArretMachine.Checked = [bool]$r.ArretMachine
        $script:CaseArretMachine.Enabled = [bool]$r.PilotageServeur
    }
    finally { $script:EnMajReglages = $false }
    Update-EtatListeMaj
    Update-ReglagesBgFenetre -Brute $r.Brute
}

function Update-ReglagesLus {
    # tout ce que la fenetre relit de la configuration en place : les reglages de la mise a jour, puis le jeton, qui se remasque (V3 : toute actualisation
    # qui relit la configuration remasque) et dont la ligne d'aide est relue
    Update-ReglagesMajFenetre
    Set-JetonAffiche $false
}

function Invoke-ChangementPilotage {
    # la case « Mises à jour décidées par la Ready Room » vient de changer : la liste se grise ou se reactive tout de suite, puis le choix est ecrit
    if (-not $script:EnMajReglages) { Update-EtatListeMaj }
    Save-ReglagesDepuisFenetre
}

function Invoke-ChangementPilotageServeur {
    # la case « Piloter le serveur depuis la Ready Room » vient de changer : le choix est écrit (comme celui du pilotage des mises à jour) ; décochée, elle grise et
    # décoche la case de l'arrêt de la machine, qui n'a pas de sens sans elle
    $pilote = [bool]$script:CasePilotageServeur.Checked
    $script:CaseArretMachine.Enabled = $pilote
    if ((-not $pilote) -and $script:CaseArretMachine.Checked) {
        $avant = $script:EnMajReglages
        $script:EnMajReglages = $true
        try { $script:CaseArretMachine.Checked = $false }
        finally { $script:EnMajReglages = $avant }
    }
    Save-ReglagesDepuisFenetre
}

function Update-EtatListeMaj {
    # case « Mises à jour décidées par la Ready Room » cochee : la liste est grisee (desactivee ; sa valeur est gardee, Save-ReglagesDepuisFenetre l'ecrit telle quelle)
    # et une mention dit qui decide (et le mode designe, si maj\etat.json en porte un) ; decochee : la liste se reactive avec la valeur gardee
    $pilote = [bool]$script:CaseMajPilotage.Checked
    $script:ListeMaj.Enabled = (-not $pilote)
    $script:MentionPilotage.Visible = $pilote
    if ($pilote) { $script:MentionPilotage.Text = (Get-MentionPilotage -Ctx $script:Ctx) } else { $script:MentionPilotage.Text = '' }
}

function Save-ReglagesDepuisFenetre {
    if ($script:EnMajReglages -or $script:EnGeste) { return }
    $mode = 'prevenir'
    if ($script:ListeMaj.SelectedIndex -eq 1) { $mode = 'automatique' }
    $pil = [bool]$script:CaseMajPilotage.Checked
    $pilServeur = [bool]$script:CasePilotageServeur.Checked
    $arret = ($pilServeur -and [bool]$script:CaseArretMachine.Checked)
    Invoke-Geste {
        $r = Save-ReglagesMaj -Ctx $script:Ctx -Mode $mode -Pilotage $pil -PilotageServeur $pilServeur -ArretMachine $arret
        [void](Update-Fenetre)
        Show-Lignes $r.Lignes
    }
}

function Get-TailleClient {
    # la taille de la zone utile : la hauteur du contenu, sans depasser l'ecran (la fenetre defile : AutoScroll) ; quand elle defile, la largeur gagne celle de l'ascenseur
    param([int]$Contenu)
    $max = [System.Windows.Forms.Screen]::FromControl($script:Form).WorkingArea.Height - 90
    if ($max -lt 640) { $max = 640 }
    if ($Contenu -le $max) { return (New-Object System.Drawing.Size(800, $Contenu)) }
    return (New-Object System.Drawing.Size((800 + [System.Windows.Forms.SystemInformation]::VerticalScrollBarWidth), $max))
}

function Invoke-DessinCadreBg {
    # le cadre « Dessins de Battleground » : trait fin et lisere or de 4 px a gauche, comme le cadre des etats (sans les filets)
    param($Ctl, $E)
    $c = $script:Charte
    $g = $E.Graphics
    $trait = New-Object System.Drawing.Pen($c.Trait, [single]1)
    $g.DrawRectangle($trait, 0, 0, ($Ctl.ClientSize.Width - 1), ($Ctl.ClientSize.Height - 1))
    $trait.Dispose()
    $or = New-Object System.Drawing.SolidBrush($c.Or)
    $g.FillRectangle($or, 0, 0, 4, $Ctl.ClientSize.Height)
    $or.Dispose()
}

function Set-PositionBoutonsBg {
    # « Parcourir… » (a droite du champ) et « Essayer la lecture » (a droite de la rangee de la coalition) : le texte mesure, plus 24 px de marge (au moins 74 px)
    foreach ($def in @(@($script:BtnBgParcourir, 758, 53), @($script:BtnBgEssayer, 758, 103))) {
        $b = $def[0]
        $w = [System.Windows.Forms.TextRenderer]::MeasureText($b.Text, $b.Font).Width + 24
        if ($w -lt 74) { $w = 74 }
        $b.Width = $w
        $b.Left = $def[1] - $w
        $b.Invalidate()
    }
    $script:ChampBgDossier.Width = [Math]::Max(120, ($script:BtnBgParcourir.Left - 6 - $script:ChampBgDossier.Left))
}

function Update-EtatCadreBg {
    # C1 : le champ du dossier, « Parcourir… », le choix de la coalition et « Essayer la lecture » sont grises tant que la case est decochee
    # sans le module du calque, tout le cadre est grise, la case comprise
    $module = Test-ModuleCalque
    $script:CaseBg.Enabled = $module
    $actif = ([bool]$script:CaseBg.Checked) -and $module
    $script:ChampBgDossier.Enabled = $actif
    $script:BtnBgParcourir.Enabled = $actif
    $script:RadioBgBleue.Enabled = $actif
    $script:RadioBgRouge.Enabled = $actif
    $script:BtnBgEssayer.Enabled = ($actif -and (-not $script:EnGeste))
}

function Update-VerifDossierBg {
    # C2 : la ligne sous le champ, a chaque choix du dossier et a chaque actualisation : le fichier de configuration trouve (son nom), la base sans mot de passe, le serveur DCS, psql ; aucune connexion a la base
    $v = Get-VerifDossierBg -Ctx $script:Ctx -Dossier ([string]$script:ChampBgDossier.Text) -Brute $script:BruteBg -Instance $script:Instance
    $script:LigneBgVerif.Text = [string]$v.Ligne
}

function Update-ReglagesBgFenetre {
    # le cadre « Dessins de Battleground » relu de la configuration en place (sans declencher son enregistrement) : la case, le dossier, la coalition (aucune au depart)
    param($Brute)
    $script:BruteBg = $Brute
    $r = Get-ReglagesBgDeBrute -Brute $Brute
    $script:EnBgReglages = $true
    try {
        $script:CaseBg.Checked = [bool]$r.Actif
        $script:ChampBgDossier.Text = [string]$r.Dossier
        $script:RadioBgBleue.Checked = ($r.Coalition -ceq 'blue')
        $script:RadioBgRouge.Checked = ($r.Coalition -ceq 'red')
    }
    finally { $script:EnBgReglages = $false }
    Update-EtatCadreBg
    Update-VerifDossierBg
}

function Get-CoalitionBgChoisie {
    if ($script:RadioBgBleue.Checked) { return 'blue' }
    if ($script:RadioBgRouge.Checked) { return 'red' }
    return ''
}

function Save-ReglagesBgDepuisFenetre {
    # C4 : la case, le choix de la coalition ou le dossier viennent de changer : ecrits par Save-ReglagesBg (le chemin de Save-ReglagesMaj)
    if ($script:EnBgReglages -or $script:EnGeste) { return }
    $actif = [bool]$script:CaseBg.Checked
    $dossier = [string]$script:ChampBgDossier.Text
    $coalition = Get-CoalitionBgChoisie
    Invoke-Geste {
        $r = Save-ReglagesBg -Ctx $script:Ctx -Actif $actif -Dossier $dossier -Coalition $coalition
        [void](Update-Fenetre)
        Show-Lignes $r.Lignes
    }
}

function Invoke-ChangementBg {
    # la case « Envoyer les dessins de Battleground... » vient de changer : le cadre se grise ou se reactive tout de suite, puis le choix est ecrit
    if (-not $script:EnBgReglages) { Update-EtatCadreBg }
    Save-ReglagesBgDepuisFenetre
}

function Invoke-ChoixDossierBg {
    # le dossier vient d'etre choisi (« Parcourir… », ou le champ qui perd le focus) : la ligne de verification, et l'ecriture s'il a change
    if ($script:EnBgReglages -or $script:EnGeste) { return }
    $actuel = [string](Get-ReglagesBgDeBrute -Brute $script:BruteBg).Dossier
    if (([string]$script:ChampBgDossier.Text).Trim() -cne $actuel) { Save-ReglagesBgDepuisFenetre }
    else { Update-VerifDossierBg }
}

function Invoke-EssaiBgDepuisFenetre {
    # C3 : « Essayer la lecture » : la lecture et la conversion de l'envoi, sans rien envoyer ni rien ecrire
    if ($script:EnGeste) { return }
    $dossier = [string]$script:ChampBgDossier.Text
    $coalition = Get-CoalitionBgChoisie
    Invoke-Geste {
        $r = Invoke-EssaiLectureBg -Ctx $script:Ctx -Instance $script:Instance -Dossier $dossier -Coalition $coalition -Brute $script:BruteBg
        Show-Lignes $r.Lignes
    }
}

function Show-ParcourirBg {
    # « Parcourir… » : le selecteur de dossier de Windows
    $d = New-Object System.Windows.Forms.FolderBrowserDialog
    $d.Description = (T 'bg_parcourir_titre')
    $d.ShowNewFolderButton = $false
    $depart = ([string]$script:ChampBgDossier.Text).Trim()
    if (($depart.Length -gt 0) -and [System.IO.Directory]::Exists($depart)) { $d.SelectedPath = $depart }
    try {
        if ($d.ShowDialog($script:Form) -eq [System.Windows.Forms.DialogResult]::OK) {
            $script:ChampBgDossier.Text = [string]$d.SelectedPath
            Invoke-ChoixDossierBg
        }
    }
    finally { $d.Dispose() }
}

function New-BoutonSimple {
    # un bouton dessine comme les boutons d'action (Invoke-DessinBouton), pose a la main sur un parent : l'oeil du jeton, les boutons de la petite fenetre
    param($Parent, [int]$X, [int]$Y, [int]$L, [int]$H, [bool]$Principal)
    $b = New-Object System.Windows.Forms.Button
    $b.Location = New-Object System.Drawing.Point($X, $Y)
    $b.Size = New-Object System.Drawing.Size($L, $H)
    $b.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $b.UseVisualStyleBackColor = $false
    $b.FlatAppearance.BorderSize = 0
    $b.Tag = @{ Principal = $Principal; Survol = $false }
    $b.Add_Paint({ param($s, $e) Invoke-DessinBouton $s $e })
    $b.Add_MouseEnter({ param($s, $e) $s.Tag.Survol = $true; $s.Invalidate() })
    $b.Add_MouseLeave({ param($s, $e) $s.Tag.Survol = $false; $s.Invalidate() })
    $b.Add_GotFocus({ param($s, $e) $s.Invalidate() })
    $b.Add_LostFocus({ param($s, $e) $s.Invalidate() })
    $Parent.Controls.Add($b)
    return $b
}

function Get-LargeurTexte {
    param([string]$Texte, $Police)
    return [System.Windows.Forms.TextRenderer]::MeasureText($Texte, $Police).Width
}

function Update-AideJeton {
    # la ligne sous le champ « Jeton » (V1) : le jeton en place masque (V2), ou en clair tant que le bouton « Afficher » est enclenche (V3) ; relue de la
    # configuration a chaque appel (lecture brute seule : ni la validation ni, au clic de « Afficher » ($Rapide), la tache planifiee), jamais gardee.
    # Seul le CHEMIN du fichier lu est garde entre deux actualisations. Trop large pour la ligne, elle perd sa fin (« laissez le champ vide... ») plutot que le jeton.
    param([bool]$Rapide = $false)
    $chemin = ''
    if ($Rapide -and ($null -ne $script:CheminConfig)) { $chemin = [string]$script:CheminConfig }
    $r = Get-ReglagesEnPlace -Ctx $script:Ctx -SansMotif $true -Chemin $chemin
    $script:CheminConfig = [string]$r.Chemin
    $l = Get-LigneAideJeton -Ctx $script:Ctx -Clair $script:JetonAffiche -Reglages $r
    if ((Get-LargeurTexte $l $script:AideJeton.Font) -gt $script:AideJeton.Width) { $l = Get-LigneAideJeton -Ctx $script:Ctx -Clair $script:JetonAffiche -Court $true -Reglages $r }
    $script:AideJeton.Text = $l
}

function Update-BoutonOeil {
    $cle = 'jeton_afficher'
    if ($script:JetonAffiche) { $cle = 'jeton_masquer' }
    $script:BtnOeil.Text = (T $cle)
}

function Set-EtatJetonAffiche {
    # l'etat « affiche » seul, SANS aucune lecture (rien ne peut lever) : la variable, le champ (UseSystemPasswordChar) et son menu / ses raccourcis (en clair, ni
    # Ctrl+C ni menu contextuel : ShortcutsEnabled faux ; remasque, ils reviennent), le texte du bouton. L'etat n'est ecrit nulle part.
    param([bool]$Affiche)
    $script:JetonAffiche = $Affiche
    $script:ChampJeton.UseSystemPasswordChar = (-not $Affiche)
    $script:ChampJeton.ShortcutsEnabled = (-not $Affiche)
    Update-BoutonOeil
    # remasque : la ligne d'aide ne garde pas le jeton en clair si la relecture qui suit ne vient pas (elle reprend l'aide neutre, sans jeton, jusque-la)
    if (-not $Affiche) { $script:AideJeton.Text = (T 'jeton_aide') }
}

function Set-JetonAffiche {
    # LE seul endroit qui bascule l'affichage en clair du jeton : l'etat (Set-EtatJetonAffiche), puis la ligne d'aide relue. Appele avec $false par le changement de
    # langue et, apres le remasque de tete d'Update-Fenetre, par toute actualisation qui relit la configuration (Update-ReglagesLus).
    param([bool]$Affiche, [bool]$Rapide = $false)
    Set-EtatJetonAffiche $Affiche
    Update-AideJeton $Rapide
}

function Switch-JetonAffiche {
    # le clic du bouton « Afficher » / « Masquer » : bascule ; sans effet pendant un geste
    if ($script:EnGeste) { return }
    Set-JetonAffiche (-not $script:JetonAffiche) $true
}

function Update-DialogueReglages {
    $script:DlgZone.Text = (@(Get-LignesReglagesEnPlace -Ctx $script:Ctx -Clair $script:DlgClair) -join "`r`n")
    $script:DlgZone.SelectionStart = 0
    $script:DlgZone.SelectionLength = 0
    $cle = 'jeton_afficher'
    if ($script:DlgClair) { $cle = 'jeton_masquer' }
    $script:DlgOeil.Text = (T $cle)
}

function Show-DialogueReglages {
    # la petite fenetre « Reglages en place » (V4) : modale, en lecture seule ; le chemin du fichier lu et chaque cle connue presente ; le jeton y est masque
    # (V2), le bouton « Afficher » le montre en clair ; la fermeture le remasque (la fenetre et son texte sont detruits : rien n'en reste)
    $c = $script:Charte
    $d = New-Object System.Windows.Forms.Form
    $d.Text = (T 'reglages_en_place')
    $d.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $d.MaximizeBox = $false
    $d.MinimizeBox = $false
    $d.ShowInTaskbar = $false
    $d.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterParent
    $d.Font = $script:Form.Font
    $d.BackColor = $c.Papier
    $d.ForeColor = $c.Texte
    $d.ClientSize = New-Object System.Drawing.Size(660, 300)
    $script:DlgClair = $false
    $zone = New-Object System.Windows.Forms.TextBox
    $zone.Multiline = $true
    $zone.ReadOnly = $true
    $zone.ShortcutsEnabled = $false      # ni Ctrl+C ni menu contextuel : le jeton montre en clair ne se copie pas d'ici
    $zone.WordWrap = $false
    $zone.ScrollBars = [System.Windows.Forms.ScrollBars]::Both
    $zone.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
    $zone.BackColor = $c.Blanc
    $zone.Font = New-Object System.Drawing.Font('Consolas', 9)
    $zone.Location = New-Object System.Drawing.Point(16, 16)
    $zone.Size = New-Object System.Drawing.Size(628, 224)
    $d.Controls.Add($zone)
    $script:DlgZone = $zone
    $script:DlgOeil = (New-BoutonSimple $d 16 254 90 30 $false)
    $script:DlgOeil.Add_Click({ $script:DlgClair = (-not $script:DlgClair); Update-DialogueReglages })
    $fermer = New-BoutonSimple $d 554 254 90 30 $true
    $fermer.Text = (T 'reg_fermer')
    $fermer.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $d.CancelButton = $fermer
    $d.AcceptButton = $fermer
    try {
        Update-DialogueReglages
        [void]$d.ShowDialog($script:Form)
    }
    finally {
        $script:DlgClair = $false
        $zone.Text = ''
        $d.Dispose()
    }
}

function New-BoutonLangue {
    # un des deux boutons a bascule FR / EN du bandeau ; Update-Selecteur lui donne son aspect (actif : or plein)
    param([string]$Cle, [int]$X)
    $c = $script:Charte
    $b = New-Object System.Windows.Forms.Button
    $b.Location = New-Object System.Drawing.Point($X, 16)
    $b.Size = New-Object System.Drawing.Size(48, 24)
    $b.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $b.UseVisualStyleBackColor = $false
    $b.FlatAppearance.BorderSize = 1
    $b.FlatAppearance.BorderColor = $c.OrSombre
    $script:Bandeau.Controls.Add($b)
    Set-CleTexte $b $Cle
    return $b
}

# ------------------------------------------------------------------ les textes de la fenetre : chaque controle garde sa cle
function Get-TexteLie {
    param($Lien)
    $s = (T $Lien.Cle)
    if ($Lien.Majuscules) { $s = $s.ToUpperInvariant() }
    return $s
}

function Set-CleTexte {
    # lie un controle a une cle de textes.ps1 : Update-Textes relit toutes les cles quand la langue change
    param($Ctl, [string]$Cle, [bool]$Majuscules)
    $lien = @{ Ctl = $Ctl; Cle = $Cle; Majuscules = $Majuscules }
    $script:Textuels += , $lien
    $Ctl.Text = (Get-TexteLie $lien)
}

function Update-Selecteur {
    $c = $script:Charte
    foreach ($def in @(@($script:BtnLangueFr, 'fr'), @($script:BtnLangueEn, 'en'))) {
        $b = $def[0]
        if ($script:Ctx.Langue -eq $def[1]) {
            $b.BackColor = $c.Or
            $b.ForeColor = $c.Nuit
            $b.Font = New-Object System.Drawing.Font($script:Form.Font, [System.Drawing.FontStyle]::Bold)
            $b.FlatAppearance.MouseOverBackColor = $c.Or
            $b.FlatAppearance.MouseDownBackColor = $c.Or
        }
        else {
            $b.BackColor = $c.Nuit
            $b.ForeColor = $c.Or
            $b.Font = $script:Form.Font
            $b.FlatAppearance.MouseOverBackColor = $c.Nuit2
            $b.FlatAppearance.MouseDownBackColor = $c.Nuit2
        }
    }
}

function Set-PositionLiens {
    # les trois liens du pied, cote a cote, chacun a la largeur de son texte (qui change avec la langue)
    $x = 16
    foreach ($l in $script:Liens) {
        $w = $l.GetPreferredSize((New-Object System.Drawing.Size(0, 0))).Width + 2
        $l.Left = $x
        $l.Width = $w
        $x += $w + 20
    }
}

function Update-Textes {
    foreach ($lien in $script:Textuels) { $lien.Ctl.Text = (Get-TexteLie $lien) }
    $script:LigneInfo.Text = ((T 'compte') + ' : ' + $script:Ctx.Compte + '  ·  ' + (T 'paquet') + ' : ' + $script:Ctx.Paquet)
    $script:Info.SetToolTip($script:LigneInfo, $script:LigneInfo.Text)
    $script:Info.SetToolTip($script:BtnLangueFr, (T 'langue_aide'))
    $script:Info.SetToolTip($script:BtnLangueEn, (T 'langue_aide'))
    $script:Info.SetToolTip($script:BtnOeil, (T 'jeton_oeil_aide'))
    $script:Info.SetToolTip($script:BtnReglages, (T 'reglages_en_place_aide'))
    $script:Info.SetToolTip($script:CasePilotageServeur, (T 'pilotage_serveur_aide'))
    $script:Info.SetToolTip($script:CaseArretMachine, (T 'arret_machine_aide'))
    Update-BoutonOeil
    Set-PositionLiens
    Set-PositionBoutons
    Set-PositionBoutonsMaj
    Set-PositionBoutonsBg
    Update-Credit
    Update-Selecteur
}

function Update-Credit {
    # la ligne de credit (l'attribution de la licence) s'affiche en entier, jamais d'ellipse : mesuree ; trop large pour le pied, elle passe
    # sur deux lignes (coupure avant « — https:// ») et le pied, avec la fenetre, grandit d'autant
    $texte = (T 'credit')
    $police = $script:Credit.Font
    $largeurUtile = 764
    $lignes = 1
    if ([System.Windows.Forms.TextRenderer]::MeasureText($texte, $police).Width -gt $largeurUtile) {
        $texte = $texte.Replace(' — https://', "`n— https://")
        $lignes = 2
    }
    $hauteur = $police.Height + 1
    $script:Credit.Text = $texte
    $script:Credit.Height = $lignes * $hauteur
    $pied = 52 + (($lignes - 1) * $hauteur)
    $script:Pied.Height = $pied
    $script:Form.ClientSize = Get-TailleClient -Contenu (1056 + $pied)
}

# ------------------------------------------------------------------ la marque : police, insigne (fichiers a cote du script)
function Initialize-PoliceMarque {
    # Oswald 600 par PrivateFontCollection ; tout echec (fichier absent, chargement refuse) : Segoe UI Semibold, sans message
    $script:FamilleMarque = $null
    $script:CollectionMarque = $null
    try {
        $fichier = [System.IO.Path]::Combine($DossierAssistant, 'marque', 'oswald-600.ttf')
        if ([System.IO.File]::Exists($fichier)) {
            $col = New-Object System.Drawing.Text.PrivateFontCollection
            $col.AddFontFile($fichier)
            if ($col.Families.Length -gt 0) {
                $script:CollectionMarque = $col
                $script:FamilleMarque = $col.Families[0]
            }
        }
    }
    catch { $script:FamilleMarque = $null }
    if ($null -eq $script:FamilleMarque) {
        try { $script:FamilleMarque = New-Object System.Drawing.FontFamily('Segoe UI Semibold') }
        catch { $script:FamilleMarque = $script:Form.Font.FontFamily }
    }
}

function New-PoliceMarque {
    param([double]$Pixels)
    try { return (New-Object System.Drawing.Font($script:FamilleMarque, [single]$Pixels, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)) }
    catch { return (New-Object System.Drawing.Font($script:Form.Font.FontFamily, [single]$Pixels, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)) }
}

function New-ImageInsigne {
    # l'insigne (PNG 128 px) reduit a Taille px, lissage de qualite ; $null s'il manque ou ne se lit pas : le bandeau reste sans image
    param([int]$Taille)
    try {
        $fichier = [System.IO.Path]::Combine($DossierAssistant, 'marque', 'insigne-ready-room-agent-128.png')
        if (-not [System.IO.File]::Exists($fichier)) { return $null }
        $source = [System.Drawing.Image]::FromFile($fichier)
        $bmp = New-Object System.Drawing.Bitmap($Taille, $Taille)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
        $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
        $g.DrawImage($source, 0, 0, $Taille, $Taille)
        $g.Dispose()
        $source.Dispose()
        return $bmp
    }
    catch { return $null }
}

# ------------------------------------------------------------------ le dessin : pastilles arrondies, cadre des etats
function Invoke-DessinPastille {
    # une pastille arrondie (GraphicsPath, lissage) : fond, trait facultatif, mot centre ; tout est dans le Tag du controle
    param($Ctl, $E)
    $d = $Ctl.Tag
    if ($null -eq $d) { return }
    $g = $E.Graphics
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::ClearTypeGridFit
    [single]$w = $Ctl.ClientSize.Width - 1
    [single]$h = $Ctl.ClientSize.Height - 1
    [single]$r = $h
    $chemin = New-Object System.Drawing.Drawing2D.GraphicsPath
    $chemin.AddArc([single]0, [single]0, $r, $r, [single]180, [single]90)
    $chemin.AddArc([single]($w - $r), [single]0, $r, $r, [single]270, [single]90)
    $chemin.AddArc([single]($w - $r), [single]($h - $r), $r, $r, [single]0, [single]90)
    $chemin.AddArc([single]0, [single]($h - $r), $r, $r, [single]90, [single]90)
    $chemin.CloseFigure()
    $pinceau = New-Object System.Drawing.SolidBrush($d.Fond)
    $g.FillPath($pinceau, $chemin)
    $pinceau.Dispose()
    if ($null -ne $d.Trait) {
        $stylo = New-Object System.Drawing.Pen($d.Trait, [single]1)
        $g.DrawPath($stylo, $chemin)
        $stylo.Dispose()
    }
    $chemin.Dispose()
    $fmt = New-Object System.Drawing.StringFormat
    $fmt.Alignment = [System.Drawing.StringAlignment]::Center
    $fmt.LineAlignment = [System.Drawing.StringAlignment]::Center
    $texte = New-Object System.Drawing.SolidBrush($d.Couleur)
    $zone = New-Object System.Drawing.RectangleF([single]0, [single]0, [single]($w + 1), [single]($h + 1))
    $g.DrawString([string]$d.Mot, $d.Police, $texte, $zone, $fmt)
    $texte.Dispose()
    $fmt.Dispose()
}

function Invoke-DessinCadre {
    # le cadre des etats : trait fin, liseré or de 4 px a gauche, filets pointilles entre les sept lignes
    param($Ctl, $E)
    $c = $script:Charte
    $g = $E.Graphics
    $l = $Ctl.ClientSize.Width
    $h = $Ctl.ClientSize.Height
    $trait = New-Object System.Drawing.Pen($c.Trait, [single]1)
    $g.DrawRectangle($trait, 0, 0, ($l - 1), ($h - 1))
    $trait.DashStyle = [System.Drawing.Drawing2D.DashStyle]::Dot
    for ($i = 1; $i -lt 7; $i++) {
        $y = 3 + ($i * 42)
        $g.DrawLine($trait, 16, $y, ($l - 14), $y)
    }
    $trait.Dispose()
    $or = New-Object System.Drawing.SolidBrush($c.Or)
    $g.FillRectangle($or, 0, 0, 4, $h)
    $or.Dispose()
}

# ------------------------------------------------------------------ les liens, la langue
function Open-Lien {
    # l'adresse exacte, par Start-Process ; une erreur s'ecrit dans le resultat, jamais une exception
    param([string]$Adresse)
    try { Start-Process -FilePath $Adresse }
    catch { Show-Lignes @((T 'ui_lien_erreur' @($Adresse, (Get-ErreurInterne -Ex $_.Exception).Message))) }
}

function Get-LignesOuverture {
    $lignes = @()
    if ($null -eq $script:Instance) { $lignes += (T 'ui_aucune_instance' @($script:Ctx.Compte, (Get-MotsSavedGames -Ctx $script:Ctx)[0])) }
    $refus = Test-DossierPaquetAdmis -Dossier $script:Ctx.Paquet
    if ($null -ne $refus) { $lignes += (T $refus @($script:Ctx.Paquet)) }
    return @($lignes)
}

function Set-LangueFenetre {
    # un clic sur FR ou EN : tous les textes changent sur-le-champ, les etats sont recalcules (titres et details), le choix est ecrit
    param([string]$Langue)
    if ($script:EnGeste) { return }
    if ($script:Ctx.Langue -eq $Langue) { return }
    $script:ResultatAvant = $script:Resultat.Text
    $script:OuvertureAvant = ($script:ResultatAvant -eq $script:TexteOuverture)
    $script:Ctx.Langue = $Langue
    $script:Ctx.Textes = (Get-TablesTextes)[$Langue]
    [void](Save-LangueChoisie -Paquet $script:Ctx.Paquet -Langue $Langue)
    Set-JetonAffiche $false
    Update-Textes
    Invoke-Geste {
        [void](Update-Fenetre)
        if ($script:OuvertureAvant) {
            $lignes = @(Get-LignesOuverture)
            $script:TexteOuverture = ($lignes -join "`r`n")
            Show-Lignes $lignes
        }
        else { $script:Resultat.Text = $script:ResultatAvant }
    }
}

# ------------------------------------------------------------------ ce que la fenetre fait : afficher ce que le noyau rend
function Update-Fenetre {
    # le remasque d'abord (V3) : avant toute lecture, qui peut lever ; Update-ReglagesLus remasque encore et relit la ligne d'aide a la fin
    Set-EtatJetonAffiche $false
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
    for ($k = 0; $k -lt 7; $k++) {
        $e = $etats[$k]
        $couleur = [string]$e.Couleur
        if (-not $script:Couleurs.ContainsKey($couleur)) { $couleur = 'gris' }
        $script:Pastilles[$k].Tag.Fond = $script:Couleurs[$couleur]
        $script:Pastilles[$k].Tag.Mot = (T ('pastille_' + $couleur))
        $script:Pastilles[$k].Invalidate()
        $script:TitresEtat[$k].Text = (T $e.Cle) + ' : ' + $e.Titre
        $script:DetailsEtat[$k].Text = $e.Detail
        $script:Info.SetToolTip($script:DetailsEtat[$k], ($e.Detail + "`r`n" + (@($e.FaitsFenetre) -join "`r`n")))
        $script:Info.SetToolTip($script:TitresEtat[$k], ($e.Detail + "`r`n" + (@($e.FaitsFenetre) -join "`r`n")))
    }
    if ($script:ChampAdresse.Text.Length -eq 0) { $script:ChampAdresse.Text = (Get-AdresseEnPlace -Ctx $script:Ctx) }
    Update-ReglagesLus
    Set-EtatBoutonsMaj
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
    foreach ($b in $script:BoutonsMaj) { $b.Enabled = $false }
    $script:BtnBgEssayer.Enabled = $false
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
        Set-EtatBoutonsMaj
        Update-EtatCadreBg
    }
}

function Confirm-EnvoiDiagnostic {
    # la boîte Oui / Non (1.10.0) ; « Non » est le choix par défaut ; rend vrai sur « Oui » seulement
    $r = [System.Windows.Forms.MessageBox]::Show($script:Form, (T 'diag_envoyer_question'), (T 'titre'), [System.Windows.Forms.MessageBoxButtons]::YesNo,
        [System.Windows.Forms.MessageBoxIcon]::Question, [System.Windows.Forms.MessageBoxDefaultButton]::Button2)
    return ($r -eq [System.Windows.Forms.DialogResult]::Yes)
}

function Invoke-DiagnosticFenetre {
    # « Enregistrer le diagnostic » : le fichier, puis, si une adresse et un jeton sont en place, l'envoi du seul rapport de l'agent sur « Oui »
    $d = Save-DiagnosticComplet -Ctx $script:Ctx -Instance $script:Instance
    $lignes = @((T 'ui_diag_ecrit' @($d.Chemin)))
    Show-Lignes $lignes
    if ($d.Envoyable -and (Confirm-EnvoiDiagnostic)) {
        $e = Send-RapportDiagnostic -Ctx $script:Ctx -Liaison $d.Liaison -Texte $d.Rapport
        if ($e.Envoye) { $lignes += (T 'diag_envoye') } else { $lignes += (T 'diag_non_envoye' @($e.Motif)) }
        Show-Lignes $lignes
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
    # la charte : bleu nuit, or, papier, carte, trait, texte, gris ; les quatre couleurs des pastilles
    $script:Charte = @{
        Nuit    = [System.Drawing.ColorTranslator]::FromHtml('#1D2B4E')
        Nuit2   = [System.Drawing.ColorTranslator]::FromHtml('#26385F')
        Or      = [System.Drawing.ColorTranslator]::FromHtml('#C9A64A')
        OrSombre = [System.Drawing.ColorTranslator]::FromHtml('#9C7E2F')
        Papier  = [System.Drawing.ColorTranslator]::FromHtml('#F4F1EA')
        Carte   = [System.Drawing.ColorTranslator]::FromHtml('#FBFAF6')
        Trait   = [System.Drawing.ColorTranslator]::FromHtml('#D9D2C1')
        Texte   = [System.Drawing.ColorTranslator]::FromHtml('#1E2433')
        Gris    = [System.Drawing.ColorTranslator]::FromHtml('#6B6F78')
        GrisClair = [System.Drawing.ColorTranslator]::FromHtml('#9AA3B8')
        Sous    = [System.Drawing.ColorTranslator]::FromHtml('#C9CFDD')
        Blanc   = [System.Drawing.Color]::White
        NuitPale = [System.Drawing.ColorTranslator]::FromHtml('#5A6683')
        Ivoire  = [System.Drawing.ColorTranslator]::FromHtml('#E6E1D3')
        GrisBord = [System.Drawing.ColorTranslator]::FromHtml('#B8BCC6')
        GrisTexte = [System.Drawing.ColorTranslator]::FromHtml('#8A8F99')
        SurvolPale = [System.Drawing.ColorTranslator]::FromHtml('#EDF0F6')
    }
    $script:Couleurs = @{
        'vert'   = [System.Drawing.ColorTranslator]::FromHtml('#3E8E5A')
        'orange' = [System.Drawing.ColorTranslator]::FromHtml('#C98A2B')
        'rouge'  = [System.Drawing.ColorTranslator]::FromHtml('#B23A3A')
        'gris'   = [System.Drawing.ColorTranslator]::FromHtml('#8A8F99')
    }
    $script:Instances = @()
    $script:Instance = $null
    $script:Boutons = @()
    $script:BoutonsMaj = @()
    $script:EnMajReglages = $false
    $script:EnBgReglages = $false
    $script:BruteBg = $null
    $script:JetonAffiche = $false
    $script:CheminConfig = ''
    $script:Textuels = @()
    $script:EnGeste = $false
    $script:EnMajListe = $false
    $script:TexteOuverture = ''
    $script:ResultatAvant = ''
    $c = $script:Charte

    $script:Form = New-Object System.Windows.Forms.Form
    $script:Form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $script:Form.MaximizeBox = $false
    $script:Form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
    $script:Form.Font = [System.Drawing.SystemFonts]::MessageBoxFont
    $script:Form.AutoScaleDimensions = New-Object System.Drawing.SizeF(96, 96)
    $script:Form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::Dpi
    $script:Form.ClientSize = New-Object System.Drawing.Size(800, 1108)
    $script:Form.AutoScroll = $true
    $script:Form.BackColor = $c.Papier
    $script:Form.ForeColor = $c.Texte
    $script:Info = New-Object System.Windows.Forms.ToolTip
    Set-CleTexte $script:Form 'titre'
    Initialize-PoliceMarque

    # ---- le bandeau : insigne, titre, sous-titre, version (le selecteur de langue est pose en dernier, plus bas)
    $script:Bandeau = New-Object System.Windows.Forms.Panel
    $script:Bandeau.Location = New-Object System.Drawing.Point(0, 0)
    $script:Bandeau.Size = New-Object System.Drawing.Size(800, 92)
    $script:Bandeau.BackColor = $c.Nuit
    $script:Form.Controls.Add($script:Bandeau)
    $filet = New-Object System.Windows.Forms.Panel
    $filet.Location = New-Object System.Drawing.Point(0, 89)
    $filet.Size = New-Object System.Drawing.Size(800, 3)
    $filet.BackColor = $c.Or
    $script:Bandeau.Controls.Add($filet)
    $image = New-ImageInsigne 70
    if ($null -ne $image) {
        $insigne = New-Object System.Windows.Forms.PictureBox
        $insigne.Location = New-Object System.Drawing.Point(18, 9)
        $insigne.Size = New-Object System.Drawing.Size(70, 70)
        $insigne.SizeMode = [System.Windows.Forms.PictureBoxSizeMode]::Zoom
        $insigne.BackColor = $c.Nuit
        $insigne.Image = $image
        $script:Bandeau.Controls.Add($insigne)
    }
    $titre = New-Etiquette '' 102 14 540 36 $false $script:Bandeau
    $titre.Font = New-PoliceMarque 25
    $titre.UseCompatibleTextRendering = $true
    $titre.ForeColor = $c.Or
    $titre.BackColor = $c.Nuit
    Set-CleTexte $titre 'bandeau_titre'
    $sous = New-Etiquette '' 104 52 540 20 $false $script:Bandeau
    $sous.ForeColor = $c.Sous
    $sous.BackColor = $c.Nuit
    Set-CleTexte $sous 'sous_titre'
    $version = New-Object System.Windows.Forms.Panel
    $version.Location = New-Object System.Drawing.Point(720, 54)
    $version.Size = New-Object System.Drawing.Size(64, 20)
    $version.BackColor = $c.Nuit
    $version.Tag = @{ Fond = $c.Nuit; Trait = $c.OrSombre; Couleur = $c.Or; Mot = ('v' + $script:Ctx.Version); Police = (New-Object System.Drawing.Font($script:Form.Font.FontFamily, 8)) }
    $version.Add_Paint({ param($s, $e) Invoke-DessinPastille $s $e })
    $script:Bandeau.Controls.Add($version)

    # ---- le corps : instance, compte et dossier
    $e0 = New-Etiquette '' 16 109 170 22 $false
    Set-CleTexte $e0 'instance'
    $script:ListeInstances = New-Object System.Windows.Forms.ComboBox
    $script:ListeInstances.DropDownStyle = [System.Windows.Forms.ComboBoxStyle]::DropDownList
    $script:ListeInstances.Location = New-Object System.Drawing.Point(190, 106)
    $script:ListeInstances.Size = New-Object System.Drawing.Size(594, 24)
    $script:Form.Controls.Add($script:ListeInstances)
    $script:LigneInfo = New-Etiquette '' 16 138 768 18 $false
    $script:LigneInfo.ForeColor = $c.Gris
    $script:LigneInfo.Font = New-Object System.Drawing.Font($script:Form.Font.FontFamily, 8.25)

    # ---- le cadre des etats : fond carte, lisere or a gauche ; par ligne, une pastille, le titre, le detail
    $script:Cadre = New-Object System.Windows.Forms.Panel
    $script:Cadre.Location = New-Object System.Drawing.Point(16, 160)
    $script:Cadre.Size = New-Object System.Drawing.Size(768, 306)
    $script:Cadre.BackColor = $c.Carte
    $script:Cadre.Add_Paint({ param($s, $e) Invoke-DessinCadre $s $e })
    $script:Form.Controls.Add($script:Cadre)
    $script:Pastilles = @()
    $script:TitresEtat = @()
    $script:DetailsEtat = @()
    $policePastille = New-Object System.Drawing.Font($script:Form.Font.FontFamily, 7.5, [System.Drawing.FontStyle]::Bold)
    for ($i = 0; $i -lt 7; $i++) {
        $y = 6 + ($i * 42)
        $p = New-Object System.Windows.Forms.Panel
        $p.Location = New-Object System.Drawing.Point(18, ($y + 1))
        $p.Size = New-Object System.Drawing.Size(82, 18)
        $p.BackColor = $c.Carte
        $p.Tag = @{ Fond = $script:Couleurs['gris']; Trait = $null; Couleur = $c.Blanc; Mot = ''; Police = $policePastille }
        $p.Add_Paint({ param($s, $e) Invoke-DessinPastille $s $e })
        $script:Cadre.Controls.Add($p)
        $t = New-Etiquette '' 110 $y 640 18 $true $script:Cadre
        $d = New-Etiquette '' 110 ($y + 18) 640 20 $false $script:Cadre
        $d.ForeColor = $c.Gris
        $script:Pastilles += $p
        $script:TitresEtat += $t
        $script:DetailsEtat += $d
    }

    # ---- le formulaire d'installation
    $e1 = New-Etiquette '' 16 480 170 22 $false
    Set-CleTexte $e1 'adresse'
    $script:ChampAdresse = New-Object System.Windows.Forms.TextBox
    $script:ChampAdresse.Location = New-Object System.Drawing.Point(190, 477)
    $script:ChampAdresse.Size = New-Object System.Drawing.Size(594, 24)
    $script:ChampAdresse.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
    $script:ChampAdresse.BackColor = $c.Blanc
    $script:Form.Controls.Add($script:ChampAdresse)
    $aideAdresse = New-Etiquette '' 190 504 594 16 $false
    $aideAdresse.ForeColor = $c.Gris
    $aideAdresse.Font = New-Object System.Drawing.Font($script:Form.Font.FontFamily, 8)
    Set-CleTexte $aideAdresse 'adresse_aide'

    $e2 = New-Etiquette '' 16 529 170 22 $false
    Set-CleTexte $e2 'jeton'
    $script:ChampJeton = New-Object System.Windows.Forms.TextBox
    $script:ChampJeton.Location = New-Object System.Drawing.Point(190, 526)
    $script:ChampJeton.Size = New-Object System.Drawing.Size(510, 24)
    $script:ChampJeton.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
    $script:ChampJeton.BackColor = $c.Blanc
    $script:ChampJeton.UseSystemPasswordChar = $true
    $script:Form.Controls.Add($script:ChampJeton)
    # le bouton a droite du champ : « Afficher » / « Masquer » (texte, pas de glyphe : une police sans le glyphe de l'oeil afficherait un carre)
    $script:BtnOeil = New-BoutonSimple $script:Form 708 525 76 26 $false
    $script:AideJeton = New-Etiquette '' 190 553 594 16 $false
    $script:AideJeton.ForeColor = $c.Gris
    $script:AideJeton.Font = New-Object System.Drawing.Font($script:Form.Font.FontFamily, 8)
    $script:AideJeton.UseMnemonic = $false

    $script:CaseAgent = New-Object System.Windows.Forms.CheckBox
    $script:CaseAgent.Checked = $true
    $script:CaseAgent.AutoSize = $true
    $script:CaseAgent.Location = New-Object System.Drawing.Point(190, 576)
    $script:Form.Controls.Add($script:CaseAgent)
    Set-CleTexte $script:CaseAgent 'case_agent'
    $script:CaseEnvoi = New-Object System.Windows.Forms.CheckBox
    $script:CaseEnvoi.Checked = $true
    $script:CaseEnvoi.AutoSize = $true
    $script:CaseEnvoi.Location = New-Object System.Drawing.Point(420, 576)
    $script:Form.Controls.Add($script:CaseEnvoi)
    Set-CleTexte $script:CaseEnvoi 'case_envoi'
    $script:CaseToutes = New-Object System.Windows.Forms.CheckBox
    $script:CaseToutes.Checked = $false
    $script:CaseToutes.AutoSize = $true
    $script:CaseToutes.Location = New-Object System.Drawing.Point(620, 576)
    $script:Form.Controls.Add($script:CaseToutes)
    Set-CleTexte $script:CaseToutes 'case_toutes'

    # ---- la mise a jour de l'agent (version 1.3.0) : le choix local, la case, puis deux boutons
    $eMaj = New-Etiquette '' 16 617 170 22 $false
    Set-CleTexte $eMaj 'maj_etiquette'
    $script:ListeMaj = New-Object System.Windows.Forms.ComboBox
    $script:ListeMaj.DropDownStyle = [System.Windows.Forms.ComboBoxStyle]::DropDownList
    $script:ListeMaj.Location = New-Object System.Drawing.Point(190, 614)
    $script:ListeMaj.Size = New-Object System.Drawing.Size(170, 24)
    $script:Form.Controls.Add($script:ListeMaj)
    $script:CaseMajPilotage = New-Object System.Windows.Forms.CheckBox
    $script:CaseMajPilotage.Checked = $false
    $script:CaseMajPilotage.AutoSize = $true
    $script:CaseMajPilotage.Location = New-Object System.Drawing.Point(376, 616)
    $script:Form.Controls.Add($script:CaseMajPilotage)
    Set-CleTexte $script:CaseMajPilotage 'maj_case_pilotage'
    # la case « Piloter le serveur depuis la Ready Room » (version 1.9.0) : sous la liste et la case du pilotage des mises à jour, à la place des cases de la 1.7.0 et de la 1.8.0 ; la fenêtre garde sa taille
    $script:CasePilotageServeur = New-Object System.Windows.Forms.CheckBox
    $script:CasePilotageServeur.Checked = $false
    $script:CasePilotageServeur.AutoSize = $true
    $script:CasePilotageServeur.Location = New-Object System.Drawing.Point(16, 644)
    $script:Form.Controls.Add($script:CasePilotageServeur)
    Set-CleTexte $script:CasePilotageServeur 'pilotage_serveur_case'
    # la case « Arrêter la machine depuis la Ready Room » (version 1.14.0) : décalée sous la précédente, grisée tant que celle-ci est décochée ; tout ce qui suit descend de 22 px
    $script:CaseArretMachine = New-Object System.Windows.Forms.CheckBox
    $script:CaseArretMachine.Checked = $false
    $script:CaseArretMachine.Enabled = $false
    $script:CaseArretMachine.AutoSize = $true
    $script:CaseArretMachine.Location = New-Object System.Drawing.Point(34, 666)
    $script:Form.Controls.Add($script:CaseArretMachine)
    Set-CleTexte $script:CaseArretMachine 'arret_machine_case'
    $script:BtnMettreAJour = New-BoutonMaj 'mettre_a_jour'
    $script:BtnRetour = New-BoutonMaj 'revenir'
    $script:BtnReglages = New-BoutonMaj 'reglages_en_place'
    $script:MentionPilotage = New-Etiquette '' 400 700 200 16 $false
    $script:MentionPilotage.ForeColor = $c.Gris
    $script:MentionPilotage.Font = New-Object System.Drawing.Font($script:Form.Font.FontFamily, 8)
    $script:MentionPilotage.UseMnemonic = $false
    $script:MentionPilotage.Visible = $false

    # ---- le calque Battleground (version 1.4.0) : un cadre sous la rangee de la mise a jour ; les boutons d'action, le resultat et le pied sont descendus de 140 px
    $script:CadreBg = New-Object System.Windows.Forms.Panel
    $script:CadreBg.Location = New-Object System.Drawing.Point(16, 734)
    $script:CadreBg.Size = New-Object System.Drawing.Size(768, 132)
    $script:CadreBg.BackColor = $c.Carte
    $script:CadreBg.Add_Paint({ param($s, $e) Invoke-DessinCadreBg $s $e })
    $script:Form.Controls.Add($script:CadreBg)
    $titreBg = New-Etiquette '' 14 6 500 18 $true $script:CadreBg
    Set-CleTexte $titreBg 'bg_cadre'
    $script:CaseBg = New-Object System.Windows.Forms.CheckBox
    $script:CaseBg.Checked = $false
    $script:CaseBg.AutoSize = $true
    $script:CaseBg.BackColor = $c.Carte
    $script:CaseBg.Location = New-Object System.Drawing.Point(14, 28)
    $script:CadreBg.Controls.Add($script:CaseBg)
    Set-CleTexte $script:CaseBg 'bg_case'
    $eBgDossier = New-Etiquette '' 14 57 160 20 $false $script:CadreBg
    Set-CleTexte $eBgDossier 'bg_etiq_dossier'
    $script:ChampBgDossier = New-Object System.Windows.Forms.TextBox
    $script:ChampBgDossier.Location = New-Object System.Drawing.Point(178, 54)
    $script:ChampBgDossier.Size = New-Object System.Drawing.Size(496, 24)
    $script:ChampBgDossier.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
    $script:ChampBgDossier.BackColor = $c.Blanc
    $script:CadreBg.Controls.Add($script:ChampBgDossier)
    $script:BtnBgParcourir = New-BoutonSimple $script:CadreBg 676 53 82 26 $false
    Set-CleTexte $script:BtnBgParcourir 'bg_parcourir'
    $script:LigneBgVerif = New-Etiquette '' 14 82 744 16 $false $script:CadreBg
    $script:LigneBgVerif.ForeColor = $c.Gris
    $script:LigneBgVerif.Font = New-Object System.Drawing.Font($script:Form.Font.FontFamily, 8)
    $script:LigneBgVerif.UseMnemonic = $false
    $eBgCoalition = New-Etiquette '' 14 106 160 20 $false $script:CadreBg
    Set-CleTexte $eBgCoalition 'bg_etiq_coalition'
    $script:RadioBgBleue = New-Object System.Windows.Forms.RadioButton
    $script:RadioBgBleue.AutoSize = $true
    $script:RadioBgBleue.Checked = $false
    $script:RadioBgBleue.BackColor = $c.Carte
    $script:RadioBgBleue.Location = New-Object System.Drawing.Point(178, 104)
    $script:CadreBg.Controls.Add($script:RadioBgBleue)
    Set-CleTexte $script:RadioBgBleue 'bg_bleue'
    $script:RadioBgRouge = New-Object System.Windows.Forms.RadioButton
    $script:RadioBgRouge.AutoSize = $true
    $script:RadioBgRouge.Checked = $false
    $script:RadioBgRouge.BackColor = $c.Carte
    $script:RadioBgRouge.Location = New-Object System.Drawing.Point(262, 104)
    $script:CadreBg.Controls.Add($script:RadioBgRouge)
    Set-CleTexte $script:RadioBgRouge 'bg_rouge'
    $script:BtnBgEssayer = New-BoutonSimple $script:CadreBg 618 100 140 28 $false
    Set-CleTexte $script:BtnBgEssayer 'bg_essayer'

    # ---- les boutons : le premier, plein bleu nuit et or ; les autres bordes de bleu nuit
    $script:BtnInstaller = New-Bouton 'installer' $true
    $script:BtnTester = New-Bouton 'tester' $false
    $script:BtnPasse = New-Bouton 'passe' $false
    $script:BtnDiagnostic = New-Bouton 'diagnostic' $false
    $script:BtnDesinstaller = New-Bouton 'desinstaller' $false
    $script:BtnActualiser = New-Bouton 'actualiser' $false
    $script:Form.AcceptButton = $script:BtnInstaller

    $lr = New-Etiquette '' 16 916 400 22 $false
    $lr.Font = New-PoliceMarque 17
    $lr.UseCompatibleTextRendering = $true
    $lr.ForeColor = $c.Nuit
    Set-CleTexte $lr 'resultat' $true
    $script:Resultat = New-Object System.Windows.Forms.TextBox
    $script:Resultat.Multiline = $true
    $script:Resultat.ReadOnly = $true
    $script:Resultat.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $script:Resultat.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
    $script:Resultat.BackColor = $c.Blanc
    $script:Resultat.Font = New-Object System.Drawing.Font('Consolas', 9)
    $script:Resultat.Location = New-Object System.Drawing.Point(16, 940)
    $script:Resultat.Size = New-Object System.Drawing.Size(768, 104)
    $script:Form.Controls.Add($script:Resultat)

    # ---- le pied : trois liens or, la ligne de credit dessous
    $script:Pied = New-Object System.Windows.Forms.Panel
    $script:Pied.Location = New-Object System.Drawing.Point(0, 1056)
    $script:Pied.Size = New-Object System.Drawing.Size(800, 52)
    $script:Pied.BackColor = $c.Nuit
    $script:Form.Controls.Add($script:Pied)
    $filetPied = New-Object System.Windows.Forms.Panel
    $filetPied.Location = New-Object System.Drawing.Point(0, 0)
    $filetPied.Size = New-Object System.Drawing.Size(800, 3)
    $filetPied.BackColor = $c.Or
    $script:Pied.Controls.Add($filetPied)
    $adresses = Get-AdressesLiens
    $script:Liens = @()
    foreach ($def in @(@('lien_github', $adresses['github']), @('lien_courriel', $adresses['courriel']), @('lien_discord', $adresses['discord']))) {
        $l = New-Object System.Windows.Forms.LinkLabel
        $l.AutoSize = $false
        $l.Height = 18
        $l.Top = 10
        $l.BackColor = $c.Nuit
        $l.LinkColor = $c.Or
        $l.ActiveLinkColor = $c.Blanc
        $l.VisitedLinkColor = $c.Or
        $l.LinkBehavior = [System.Windows.Forms.LinkBehavior]::AlwaysUnderline
        $l.Tag = [string]$def[1]
        $l.Add_LinkClicked({ param($s, $e) Open-Lien ([string]$s.Tag) })
        $script:Info.SetToolTip($l, [string]$def[1])
        $script:Pied.Controls.Add($l)
        Set-CleTexte $l ([string]$def[0])
        $script:Liens += $l
    }
    $credit = New-Etiquette (T 'credit') 16 31 768 16 $false $script:Pied
    $credit.AutoEllipsis = $false
    $script:Credit = $credit
    $credit.ForeColor = $c.GrisClair
    $credit.BackColor = $c.Nuit
    $credit.Font = New-Object System.Drawing.Font($script:Form.Font.FontFamily, 8)

    # ---- le selecteur de langue : deux boutons a bascule, dans le bandeau
    $script:BtnLangueFr = New-BoutonLangue 'langue_fr' 688
    $script:BtnLangueEn = New-BoutonLangue 'langue_en' 736
    $script:BtnLangueFr.Add_Click({ Set-LangueFenetre 'fr' })
    $script:BtnLangueEn.Add_Click({ Set-LangueFenetre 'en' })

    $script:BtnInstaller.Add_Click({
            Invoke-Geste {
                $r = Invoke-Installation -Ctx $script:Ctx -Instance $script:Instance -Adresse $script:ChampAdresse.Text -Jeton $script:ChampJeton.Text -AvecAgent $script:CaseAgent.Checked -AvecEnvoi $script:CaseEnvoi.Checked -ToutesInstances ($script:CaseAgent.Checked -and $script:CaseToutes.Checked)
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
                Invoke-DiagnosticFenetre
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
    $script:BtnMettreAJour.Add_Click({
            Invoke-Geste {
                $r = Invoke-MiseAJour -Ctx $script:Ctx
                [void](Update-Fenetre)
                Show-Lignes $r.Lignes
            }
        })
    $script:BtnRetour.Add_Click({
            Invoke-Geste {
                $r = Invoke-RetourPrecedente -Ctx $script:Ctx
                [void](Update-Fenetre)
                Show-Lignes $r.Lignes
            }
        })
    $script:BtnReglages.Add_Click({ Show-DialogueReglages })
    $script:BtnOeil.Add_Click({ Switch-JetonAffiche })
    $script:ListeMaj.Add_SelectedIndexChanged({ Save-ReglagesDepuisFenetre })
    $script:CaseMajPilotage.Add_CheckedChanged({ Invoke-ChangementPilotage })
    $script:CasePilotageServeur.Add_CheckedChanged({ Invoke-ChangementPilotageServeur })
    $script:CaseArretMachine.Add_CheckedChanged({ Save-ReglagesDepuisFenetre })
    $script:CaseBg.Add_CheckedChanged({ Invoke-ChangementBg })
    $script:RadioBgBleue.Add_CheckedChanged({ param($s, $e) if ($s.Checked) { Save-ReglagesBgDepuisFenetre } })
    $script:RadioBgRouge.Add_CheckedChanged({ param($s, $e) if ($s.Checked) { Save-ReglagesBgDepuisFenetre } })
    $script:ChampBgDossier.Add_Validated({ Invoke-ChoixDossierBg })
    $script:BtnBgParcourir.Add_Click({ Show-ParcourirBg })
    $script:BtnBgEssayer.Add_Click({ Invoke-EssaiBgDepuisFenetre })
    $script:EnMajListe = $false
    $script:ListeInstances.Add_SelectedIndexChanged({
            if ($script:EnMajListe) { return }
            $nom = [string]$script:ListeInstances.SelectedItem
            foreach ($i in $script:Instances) { if ($i.Nom -eq $nom) { $script:Instance = $i } }
            Invoke-Geste { [void](Update-Fenetre) }
        })

    # ------------------------------------------------------------------ l'ouverture
    try {
        Update-Textes
        [void](Update-Fenetre)
        $lignes = @(Get-LignesOuverture)
        $script:TexteOuverture = ($lignes -join "`r`n")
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
