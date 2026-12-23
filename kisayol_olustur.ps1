# FaceID kisayolunu (amblemli) bu klasore olusturur. Kisayol istenen her yere tasinabilir/kopyalanabilir;
# proje klasoru tasinirsa bu betigi yeni yerde bir kez calistirin (kurulum.ps1 de calistirir).
#   powershell -ExecutionPolicy Bypass -File kisayol_olustur.ps1 [-Masaustu]
param([switch]$Masaustu)
$ws = New-Object -ComObject WScript.Shell
$hedefler = @(Join-Path $PSScriptRoot 'FaceID.lnk')
if ($Masaustu) { 
    $m = Join-Path ([Environment]::GetFolderPath('Desktop')) 'FaceID.lnk'
    # masaustunde baska bir klasorun FaceID kisayolu varsa uzerine yazma
    if ((Test-Path $m) -and $ws.CreateShortcut($m).WorkingDirectory -ne $PSScriptRoot) { $m = Join-Path (Split-Path $m) "FaceID ($(Split-Path $PSScriptRoot -Leaf)).lnk" }
    $hedefler += $m
}
foreach ($y in $hedefler) {
    $k = $ws.CreateShortcut($y)
    $k.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'
    $k.Arguments = '"' + (Join-Path $PSScriptRoot 'FaceID_Ac.vbs') + '"'
    $k.WorkingDirectory = $PSScriptRoot
    $k.IconLocation = (Join-Path $PSScriptRoot 'faceid.ico') + ',0'
    $k.Description = 'FaceID: sistemi calistirir ve arayuzu acar'
    $k.Save()
    Write-Output "Kisayol: $y"
}
