# Met l'ecran de la machine Windows de l'action a une resolution ou la fenetre de l'assistant tient en entier (elle fait environ
# 820 x 840 pixels). Meilleur effort : si le mode n'existe pas, on garde l'ecran tel quel (la capture se rabat sur PrintWindow).
param([int]$Largeur = 1920, [int]$Hauteur = 1080)
$ErrorActionPreference = 'Continue'
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class EcranNatif {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Ansi)]
    public struct DEVMODE {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmDeviceName;
        public short dmSpecVersion, dmDriverVersion, dmSize, dmDriverExtra;
        public int dmFields;
        public int dmPositionX, dmPositionY, dmDisplayOrientation, dmDisplayFixedOutput;
        public short dmColor, dmDuplex, dmYResolution, dmTTOption, dmCollate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmFormName;
        public short dmLogPixels;
        public int dmBitsPerPel, dmPelsWidth, dmPelsHeight, dmDisplayFlags, dmDisplayFrequency;
        public int dmICMMethod, dmICMIntent, dmMediaType, dmDitherType, dmReserved1, dmReserved2, dmPanningWidth, dmPanningHeight;
    }
    [DllImport("user32.dll", CharSet = CharSet.Ansi)] public static extern bool EnumDisplaySettings(string dev, int mode, ref DEVMODE dm);
    [DllImport("user32.dll", CharSet = CharSet.Ansi)] public static extern int ChangeDisplaySettings(ref DEVMODE dm, int flags);
    public static string Regler(int w, int h) {
        DEVMODE dm = new DEVMODE();
        dm.dmSize = (short)Marshal.SizeOf(typeof(DEVMODE));
        bool cur = EnumDisplaySettings(null, -1, ref dm);
        string rep = "taille " + dm.dmSize + " ; courant " + cur + " " + dm.dmPelsWidth + "x" + dm.dmPelsHeight + " ; modes :";
        int i = 0; int trouve = -1;
        DEVMODE m = new DEVMODE();
        System.Collections.Generic.HashSet<string> vus = new System.Collections.Generic.HashSet<string>();
        while (true) {
            m = new DEVMODE(); m.dmSize = (short)Marshal.SizeOf(typeof(DEVMODE));
            if (!EnumDisplaySettings(null, i, ref m)) break;
            string k = m.dmPelsWidth + "x" + m.dmPelsHeight;
            if (vus.Add(k)) rep += " " + k;
            if (m.dmPelsWidth == w && m.dmPelsHeight == h && m.dmBitsPerPel == 32 && trouve < 0) trouve = i;
            i++;
        }
        if (trouve < 0) return rep + " ; mode demande absent";
        m = new DEVMODE(); m.dmSize = (short)Marshal.SizeOf(typeof(DEVMODE));
        EnumDisplaySettings(null, trouve, ref m);
        m.dmFields = 0x80000 | 0x100000 | 0x40000;
        int r = ChangeDisplaySettings(ref m, 0);
        return rep + " ; ChangeDisplaySettings " + r;
    }
}
'@
Write-Host ([EcranNatif]::Regler($Largeur, $Hauteur))
Start-Sleep -Seconds 3
Add-Type -AssemblyName System.Windows.Forms
$e = [System.Windows.Forms.SystemInformation]::VirtualScreen
Write-Host ('ecran : ' + $e.Width + 'x' + $e.Height)
