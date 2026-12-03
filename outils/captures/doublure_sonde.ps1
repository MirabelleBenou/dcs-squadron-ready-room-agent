
# ---- captures : doublure de la sonde reseau (ajoutee a la fin de la copie de noyau.ps1 du faux paquet, jamais au paquet livre).
# Elle rend ce que rendrait une sonde reussie, avec les VRAIS textes (Get-Texte) et la meme forme d'objet que Invoke-Sonde ;
# seules les valeurs sont fictives : hote, port, emetteur, date d'expiration affichee.
function Invoke-Sonde {
    param($Ctx, [string]$Adresse, [string]$Jeton)
    $u = [System.Uri]$Adresse
    $hote = $u.DnsSafeHost
    $port = $u.Port
    $emetteur = "Let's Encrypt"
    $etapes = @(
        [pscustomobject]@{ Cle = 'nom'; Etat = 'ok'; Texte = (Get-Texte $Ctx 'sonde_nom_ok' @($hote)) },
        [pscustomobject]@{ Cle = 'connexion'; Etat = 'ok'; Texte = (Get-Texte $Ctx 'sonde_connexion_ok' @($hote, [string]$port)) },
        [pscustomobject]@{ Cle = 'certificat'; Etat = 'ok'; Texte = (Get-Texte $Ctx 'sonde_cert_ok' @($emetteur, '2027-02-17')) },
        [pscustomobject]@{ Cle = 'jeton'; Etat = 'ok'; Texte = (Get-Texte $Ctx 'sonde_jeton_ok') }
    )
    $r = [pscustomobject]@{
        Heure = [DateTime]::new(2026, 12, 2, 3, 0, 0, [DateTimeKind]::Utc); Adresse = $Adresse; Hote = $hote; Port = $port
        Verdict = 'jeton_accepte'; Code = 422; Emetteur = $emetteur
        ExpireUtc = [DateTime]::UtcNow.AddDays(60)      # pour que l'etat reste vert quelle que soit la date du run ; le texte affiche une date fixe
        Resume = ''; Etapes = @($etapes)
    }
    $Ctx.Sonde = $r
    return $r
}
