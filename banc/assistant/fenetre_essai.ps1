# Banc de l'assistant (version 1.4.0) : les fonctions de la FENETRE (assistant.ps1) jouees sans Windows.
# Charge par essai_assistant.ps1 (point-virgule : dot-source) pour l'operation « fenetre ». Pas de WinForms : les controles sont des objets factices
# (Text, Enabled, Checked...) ; les fonctions jouees sont les VRAIES, extraites de assistant.ps1 par l'arbre syntaxique (le fichier n'est jamais execute).
# Les fonctions qui touchent WinForms (mesure d'un texte, relance des etats, des textes, des geste) sont remplacees par des doublures ci-dessous.
# Le jeton entier n'est jamais rendu : la sortie le remplace par <JETON> et dit seulement s'il y etait.

function Hide-JetonSortie {
    param([string]$Texte, [string]$Jeton)
    if ([string]::IsNullOrEmpty($Jeton)) { return $Texte }
    return $Texte.Replace($Jeton, '<JETON>')
}

function Test-ContientJeton {
    param([string]$Texte, [string]$Jeton)
    if ([string]::IsNullOrEmpty($Jeton)) { return $false }
    return $Texte.Contains($Jeton)
}

function New-Faux {
    param([hashtable]$P)
    return (New-Object PSObject -Property $P)
}

function Import-FonctionsFenetre {
    # les fonctions voulues de assistant.ps1, par leur arbre syntaxique : rend leur texte (a dot-sourcer par l'appelant, au niveau du script)
    param([string]$Chemin, [string[]]$Noms)
    $jetons = $null
    $erreurs = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($Chemin, [ref]$jetons, [ref]$erreurs)
    $defs = @($ast.FindAll({ param($n) ($n -is [System.Management.Automation.Language.FunctionDefinitionAst]) -and ($Noms -contains $n.Name) }, $true))
    $manque = @($Noms | Where-Object { $n = $_; -not (@($defs | Where-Object { $_.Name -eq $n }).Count -gt 0) })
    if ($manque.Count -gt 0) { throw ('fonctions absentes de assistant.ps1 : ' + ($manque -join ', ')) }
    return @($defs | ForEach-Object { $_.Extent.Text })
}

# des compteurs sur les deux lectures que la ligne d'aide et « Afficher » ne doivent plus faire (la tache planifiee, la validation complete)
$script:NbTache = 0
$script:NbValidation = 0
$script:OrigTache = ${function:Get-TacheEnvoi}
$script:OrigValidation = ${function:Get-ConfigurationEnvoi}
function Get-TacheEnvoi { param([string]$Nom) $script:NbTache++; return (& $script:OrigTache -Nom $Nom) }
function Get-ConfigurationEnvoi { param([string]$Chemin) $script:NbValidation++; return (& $script:OrigValidation -Chemin $Chemin) }

$script:NomsFonctionsFenetre = @('T', 'Update-AideJeton', 'Update-BoutonOeil', 'Set-EtatJetonAffiche', 'Set-JetonAffiche', 'Switch-JetonAffiche', 'Update-ReglagesLus', 'Update-ReglagesMajFenetre',
    'Update-EtatListeMaj', 'Invoke-ChangementPilotage', 'Invoke-ChangementPilotageServeur', 'Save-ReglagesDepuisFenetre', 'Set-LangueFenetre', 'Show-Lignes',
    'Update-EtatCadreBg', 'Update-VerifDossierBg', 'Update-ReglagesBgFenetre', 'Get-CoalitionBgChoisie', 'Save-ReglagesBgDepuisFenetre', 'Invoke-ChangementBg', 'Invoke-ChoixDossierBg',
    'Invoke-EssaiBgDepuisFenetre', 'Invoke-DiagnosticFenetre')

function Initialize-FenetreFactice {
    param($Ctx)
    $script:Ctx = $Ctx
    $script:JetonAffiche = $false
    $script:EnGeste = $false
    $script:EnMajReglages = $false
    $script:TexteOuverture = ''
    $script:ResultatAvant = ''
    $script:OuvertureAvant = $false
    $script:ChampJeton = New-Faux @{ Text = 'saisie-du-banc'; UseSystemPasswordChar = $true; ShortcutsEnabled = $true }
    $script:CheminConfig = ''
    $script:Instance = $null
    $script:Leve = $false
    $script:AideJeton = New-Faux @{ Text = ''; Width = 594; Font = 'police-factice' }
    $script:BtnOeil = New-Faux @{ Text = '' }
    $script:ListeMaj = New-Faux @{ Items = (New-Object System.Collections.ArrayList); SelectedIndex = 0; Enabled = $true }
    $script:CaseMajPilotage = New-Faux @{ Checked = $false }
    $script:CasePilotageServeur = New-Faux @{ Checked = $false }
    $script:CaseArretMachine = New-Faux @{ Checked = $false; Enabled = $false }
    $script:MentionPilotage = New-Faux @{ Text = ''; Visible = $false }
    # le cadre « Dessins de Battleground » (1.4.0) : les controles factices que les vraies fonctions de la fenetre lisent et posent
    $script:EnBgReglages = $false
    $script:BruteBg = $null
    $script:CaseBg = New-Faux @{ Checked = $false; Enabled = $true }
    $script:ChampBgDossier = New-Faux @{ Text = ''; Enabled = $true }
    $script:BtnBgParcourir = New-Faux @{ Enabled = $true }
    $script:RadioBgBleue = New-Faux @{ Checked = $false; Enabled = $true }
    $script:RadioBgRouge = New-Faux @{ Checked = $false; Enabled = $true }
    $script:BtnBgEssayer = New-Faux @{ Enabled = $true }
    $script:LigneBgVerif = New-Faux @{ Text = '' }
    $script:Resultat = New-Faux @{ Text = ''; SelectionStart = 0 }
    Add-Member -InputObject $script:Resultat -MemberType ScriptMethod -Name ScrollToCaret -Value { } -Force
    $script:Infobulles = New-Object System.Collections.ArrayList
    $script:Info = New-Faux @{}
    Add-Member -InputObject $script:Info -MemberType ScriptMethod -Name SetToolTip -Force -Value { param($c, $t) $null = $script:Infobulles.Add([string]$t) }
    $script:AppelsUpdateTextes = 0
    $script:NbQuestions = 0
    $script:ReponseDiag = $false
}

# doublures : tout ce qui est WinForms
function Get-LargeurTexte { param([string]$Texte, $Police) return ($Texte.Length * 6) }
function Invoke-Geste { param([scriptblock]$Action) & $Action }
function Update-Fenetre { Update-ReglagesLus; return $null }
function Update-Textes { $script:AppelsUpdateTextes++ }
function Get-LignesOuverture { return @() }
# la boite Oui / Non du diagnostic (1.10.0) : la reponse est celle de l'etape, et chaque question posee est comptee
function Confirm-EnvoiDiagnostic { $script:NbQuestions++; return [bool]$script:ReponseDiag }

function Get-ObservationFenetre {
    param([string]$Jeton)
    $aide = [string]$script:AideJeton.Text
    return @{
        affiche = [bool]$script:JetonAffiche
        champ_masque = [bool]$script:ChampJeton.UseSystemPasswordChar
        champ_raccourcis = [bool]$script:ChampJeton.ShortcutsEnabled
        champ_texte = [string]$script:ChampJeton.Text
        nb_tache = [int]$script:NbTache
        nb_validation = [int]$script:NbValidation
        a_leve = [bool]$script:Leve
        aide = (Hide-JetonSortie $aide $Jeton)
        aide_clair = (Test-ContientJeton $aide $Jeton)
        bouton = [string]$script:BtnOeil.Text
        liste_active = [bool]$script:ListeMaj.Enabled
        liste_index = [int]$script:ListeMaj.SelectedIndex
        liste_valeurs = @($script:ListeMaj.Items | ForEach-Object { [string]$_ })
        bg_case = [bool]$script:CaseBg.Checked
        bg_dossier = [string]$script:ChampBgDossier.Text
        bg_case_actif = [bool]$script:CaseBg.Enabled
        bg_champ_actif = [bool]$script:ChampBgDossier.Enabled
        bg_parcourir_actif = [bool]$script:BtnBgParcourir.Enabled
        bg_bleue = [bool]$script:RadioBgBleue.Checked
        bg_rouge = [bool]$script:RadioBgRouge.Checked
        bg_radios_actifs = [bool]($script:RadioBgBleue.Enabled -and $script:RadioBgRouge.Enabled)
        bg_essayer_actif = [bool]$script:BtnBgEssayer.Enabled
        bg_verif = [string]$script:LigneBgVerif.Text
        pilotage = [bool]$script:CaseMajPilotage.Checked
        pilotage_serveur = [bool]$script:CasePilotageServeur.Checked
        arret_machine = [bool]$script:CaseArretMachine.Checked
        arret_actif = [bool]$script:CaseArretMachine.Enabled
        mention = [string]$script:MentionPilotage.Text
        mention_visible = [bool]$script:MentionPilotage.Visible
        resultat = (Hide-JetonSortie ([string]$script:Resultat.Text) $Jeton)
        resultat_clair = (Test-ContientJeton ([string]$script:Resultat.Text) $Jeton)
        infobulles_clair = [bool](@($script:Infobulles | Where-Object { Test-ContientJeton $_ $Jeton }).Count -gt 0)
        infobulles = $script:Infobulles.Count
        nb_questions = [int]$script:NbQuestions
    }
}

function Invoke-EtapeFenetre {
    param($Etape, [string]$Jeton, [string]$Chemin)
    $a = [string]$Etape.a
    switch ($a) {
        'ouvrir' { Update-Textes; Update-ReglagesLus }                      # l'ouverture : les textes, puis Update-Fenetre (ici sa part qui relit la configuration)
        'actualiser' { Update-ReglagesLus }                                  # le bouton « Actualiser », un geste, tout ce qui appelle Update-Fenetre
        'bascule' { Switch-JetonAffiche }                                    # le clic du bouton
        'actualiser_leve' {
            # le vrai Update-Fenetre (renomme), dont la premiere lecture (Get-Situation) leve : le jeton doit deja etre masque
            $script:Leve = $false
            ${function:Get-Situation} = { param($Ctx) throw 'lecture en echec du banc' }      # locale a cette etape (le vrai Get-Situation revient apres)
            try { $null = Update-FenetreReelle } catch { $script:Leve = $true }
        }
        'bascule_en_geste' { $script:EnGeste = $true; Switch-JetonAffiche; $script:EnGeste = $false }
        'langue' { Set-LangueFenetre ([string]$Etape.langue) }
        'saisir' { $script:ChampJeton.Text = [string]$Etape.texte }
        'pilotage' { $script:CaseMajPilotage.Checked = [bool]$Etape.coche; Invoke-ChangementPilotage }
        'pilotage_serveur' { $script:CasePilotageServeur.Checked = [bool]$Etape.coche; Invoke-ChangementPilotageServeur }
        'arret_machine' { if ($script:CaseArretMachine.Enabled) { $script:CaseArretMachine.Checked = [bool]$Etape.coche; Save-ReglagesDepuisFenetre } }      # une case grisee ne se clique pas
        'liste' { $script:ListeMaj.SelectedIndex = [int]$Etape.index }      # un choix de la liste (le clic rend Save-ReglagesDepuisFenetre)
        'bg_case' { $script:CaseBg.Checked = [bool]$Etape.coche; Invoke-ChangementBg }
        'bg_coalition' {
            if ([string]$Etape.coalition -eq 'red') { $script:RadioBgRouge.Checked = $true; $script:RadioBgBleue.Checked = $false } else { $script:RadioBgBleue.Checked = $true; $script:RadioBgRouge.Checked = $false }
            Save-ReglagesBgDepuisFenetre
        }
        'bg_dossier' { $script:ChampBgDossier.Text = [string]$Etape.texte; Invoke-ChoixDossierBg }
        'bg_essayer' { Invoke-EssaiBgDepuisFenetre }
        'diagnostic' { $script:ReponseDiag = ([string]$Etape.reponse -eq 'oui'); Invoke-DiagnosticFenetre }      # « Enregistrer le diagnostic »
        'liste_choisie' { $script:ListeMaj.SelectedIndex = [int]$Etape.index; Save-ReglagesDepuisFenetre }
        'infobulles' {
            # ce que Update-Fenetre pose : le detail et les faits de la fenetre, de chaque etat, plus l'aide de l'oeil
            $inst = $null
            foreach ($i in @(Get-InstancesDcs -Ctx $script:Ctx)) { if ($i.Nom -eq [string]$Etape.instance) { $inst = $i } }
            foreach ($e in @(Get-Etats -Ctx $script:Ctx -Instance $inst)) {
                $script:Info.SetToolTip($null, ($e.Detail + "`r`n" + (@($e.FaitsFenetre) -join "`r`n")))
            }
            $script:Info.SetToolTip($null, (T 'jeton_oeil_aide'))
        }
        default { throw ('etape inconnue : ' + $a) }
    }
}

function Invoke-EssaiFenetre {
    param($Op, $Ctx, [string]$Chemin)
    $jeton = [string](Get-OptFenetre $Op 'jeton' '')
    Initialize-FenetreFactice -Ctx $Ctx
    $obs = New-Object System.Collections.ArrayList
    foreach ($etape in @($Op.etapes)) {
        Invoke-EtapeFenetre -Etape $etape -Jeton $jeton -Chemin $Chemin
        $null = $obs.Add((Get-ObservationFenetre -Jeton $jeton))
    }
    return @{ observations = @($obs); infobulles_total = $script:Infobulles.Count; appels_update_textes = $script:AppelsUpdateTextes }
}

function Get-OptFenetre {
    param($Obj, [string]$Nom, $Defaut)
    $p = $Obj.PSObject.Properties[$Nom]
    if ($null -eq $p) { return $Defaut }
    return $p.Value
}
