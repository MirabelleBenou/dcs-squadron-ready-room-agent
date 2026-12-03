# Ouvre la VRAIE fenetre de l'assistant (assistant\assistant.ps1 du faux paquet pose par preparer_monde.ps1, sans modification),
# clique « Tester la liaison » comme le ferait l'administrateur, puis photographie la fenetre entiere et la ferme.
# Windows PowerShell 5.1, session interactive. Usage :
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -File capturer_assistant.ps1 -Lang fr -Sortie fr.png [-Paquet ...] [-Monde ...]
# Le code de sortie est 0 ; le succes se juge a l'existence du PNG (et de <png>.log).
param(
    [ValidateSet('fr', 'en')][string]$Lang = 'fr',
    [string]$Sortie,
    [string]$Paquet = 'C:\ReadyRoom-Agent-RRA-V1.0.0',
    [string]$Monde = 'C:\ReadyRoom-Captures'
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class CapNatif {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint flags);
    [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr h, int attr, out RECT r, int size);
}
'@

$script:Journal = New-Object System.Collections.ArrayList
function Write-Journal { param([string]$M) $null = $script:Journal.Add($M); Write-Host $M }
function Save-Journal { [System.IO.File]::WriteAllLines(($Sortie + '.log'), [string[]]@($script:Journal)) }

$env:RR_BANC_MONDE = Join-Path $Monde 'ctrl\monde.json'
$env:RR_BANC_APPELS = Join-Path $Monde 'ctrl\appels.jsonl'
$script:Etape = 0
$script:Compteur = 0

function Get-Rect {
    param($Hwnd)
    $r = New-Object CapNatif+RECT
    $ok = [CapNatif]::DwmGetWindowAttribute($Hwnd, 9, [ref]$r, 16)
    if ($ok -ne 0) { [void][CapNatif]::GetWindowRect($Hwnd, [ref]$r) }
    return $r
}

function Save-Capture {
    param($Fenetre)
    $h = $Fenetre.Handle
    $r = Get-Rect $h
    $w = $r.Right - $r.Left
    $hh = $r.Bottom - $r.Top
    $ecran = [System.Windows.Forms.SystemInformation]::VirtualScreen
    Write-Journal ('ecran ' + $ecran.Width + 'x' + $ecran.Height + ' ; fenetre ' + $r.Left + ',' + $r.Top + ' ' + $w + 'x' + $hh)
    $bmp = New-Object System.Drawing.Bitmap($w, $hh)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    if (($r.Left -ge $ecran.Left) -and ($r.Top -ge $ecran.Top) -and ($r.Right -le $ecran.Right) -and ($r.Bottom -le $ecran.Bottom)) {
        $g.CopyFromScreen($r.Left, $r.Top, 0, 0, (New-Object System.Drawing.Size($w, $hh)))
        Write-Journal 'methode : CopyFromScreen'
    }
    else {
        # la fenetre deborde de l'ecran : PrintWindow rend toute la fenetre, barre de titre comprise, sans la voir a l'ecran
        $r0 = New-Object CapNatif+RECT
        [void][CapNatif]::GetWindowRect($h, [ref]$r0)
        $grand = New-Object System.Drawing.Bitmap(($r0.Right - $r0.Left), ($r0.Bottom - $r0.Top))
        $g2 = [System.Drawing.Graphics]::FromImage($grand)
        $hdc = $g2.GetHdc()
        [void][CapNatif]::PrintWindow($h, $hdc, 2)
        $g2.ReleaseHdc($hdc)
        $g2.Dispose()
        $g.DrawImage($grand, (New-Object System.Drawing.Rectangle(0, 0, $w, $hh)), ($r.Left - $r0.Left), ($r.Top - $r0.Top), $w, $hh, [System.Drawing.GraphicsUnit]::Pixel)
        $grand.Dispose()
        Write-Journal 'methode : PrintWindow'
    }
    $g.Dispose()
    $bmp.Save($Sortie, [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
    Write-Journal ('PNG ecrit : ' + $w + 'x' + $hh)
}

function Save-Ecran {
    # diagnostic : tout l'ecran (a la place d'une fenetre qui ne vient pas)
    $e = [System.Windows.Forms.SystemInformation]::VirtualScreen
    Write-Journal ('ecran ' + $e.Width + 'x' + $e.Height)
    $b = New-Object System.Drawing.Bitmap($e.Width, $e.Height)
    $g = [System.Drawing.Graphics]::FromImage($b)
    $g.CopyFromScreen($e.Left, $e.Top, 0, 0, $e.Size)
    $g.Dispose()
    $b.Save($Sortie + '.ecran.png', [System.Drawing.Imaging.ImageFormat]::Png)
    $b.Dispose()
}

$script:Minuteur = New-Object System.Windows.Forms.Timer
$script:Minuteur.Interval = 500
$script:Minuteur.Add_Tick({
        try {
            $script:Compteur++
            $fen = $null
            foreach ($f in [System.Windows.Forms.Application]::OpenForms) { if ($f.Visible) { $fen = $f; break } }
            if ($null -eq $fen) {
                if ($script:Compteur -gt 60) { Write-Journal 'aucune fenetre'; Save-Ecran; Save-Journal; $script:Minuteur.Stop(); [Environment]::Exit(3) }
                return
            }
            if ($script:Etape -eq 0) {
                $fen.Location = New-Object System.Drawing.Point(0, 0)
                $fen.Activate()
                # l'ecran de l'action (1024 x 768) est plus bas que la fenetre : Windows la rogne a la hauteur de l'ecran. On leve ce plafond
                # (MaximumSize) et on remet la taille que l'assistant a demandee : 800 de large, 744 + la hauteur du pied.
                $fen.MaximumSize = New-Object System.Drawing.Size(2000, 2000)
                $fen.ClientSize = New-Object System.Drawing.Size(800, (744 + $script:Pied.Height))
                Write-Journal ('client ' + $fen.ClientSize.Width + 'x' + $fen.ClientSize.Height + ' ; pied ' + $script:Pied.Height)
                $script:Btn = $script:BtnTester
                if (-not $script:BtnTester.Enabled) { throw 'Tester la liaison est inactif' }
                $script:BtnTester.PerformClick()
                $script:Etape = 1
                Write-Journal 'clic Tester la liaison'
                return
            }
            if ($script:Etape -eq 1) {
                if ($script:EnGeste) { return }
                $fen.ActiveControl = $null
                $ecran = [System.Windows.Forms.SystemInformation]::VirtualScreen
                [System.Windows.Forms.Cursor]::Position = New-Object System.Drawing.Point(($ecran.Right - 1), ($ecran.Bottom - 1))
                $script:Etape = 2
                return
            }
            if ($script:Etape -eq 2) {
                $script:Etape = 3
                Write-Journal ('bounds ' + $fen.Bounds.ToString() + ' ; client ' + $fen.ClientSize.ToString() + ' ; max ' + $fen.MaximumSize.ToString())
                Save-Ecran
                Save-Capture $fen
                Save-Journal
                $script:Minuteur.Stop()
                $fen.Close()
            }
        }
        catch {
            Write-Journal ('ERREUR : ' + $_.Exception.Message + ' @ ' + $_.InvocationInfo.PositionMessage)
            Save-Journal
            [Environment]::Exit(4)
        }
    })
$script:Minuteur.Start()
try {

# la vraie fenetre : assistant.ps1 charge dans cette portee (le « . » laisse ses fonctions et ses variables a la portee du minuteur)
$ErrorActionPreference = 'Continue'
. (Join-Path $Paquet 'assistant\assistant.ps1') -Eleve -Compte 'DCS-SERVER\dcs' -Langue $Lang
}
catch { Write-Journal ('ERREUR assistant : ' + $_.Exception.Message + ' @ ' + $_.InvocationInfo.PositionMessage); Save-Journal; [Environment]::Exit(5) }
