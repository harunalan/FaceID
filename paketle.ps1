# FaceID'yi sunucuya tasimak icin HAZIR KLASOR olusturur (proje klasorunun yanina: FaceID_IIS):
#   powershell -ExecutionPolicy Bypass -File paketle.ps1            -> program + Python + modeller + kisiler + yetkiler + saatler + gecis kayitlari
#   powershell -ExecutionPolicy Bypass -File paketle.ps1 -Videolu   -> gecis videolari da (on binlerce kucuk dosya; kopyalamasi uzun surer)
#   ... -Hedef D:\FaceID_IIS                                        -> baska bir yere
# Klasor kendi kendine yeterlidir: sunucuda Python ya da internet gerekmez. Sunucudaki adimlar: IIS_KURULUM.md
# KLASORE GIRMEZ: .env ve cihaz sifreleri (yalniz bu bilgisayarda cozulur), data\eski (yedekler), data\log,
# kapi gunlugu ve kapi modu (sunucuda DENEME modunda baslar).
# DIKKAT: yuz fotograflari, yuz imzalari (biyometrik veri) ve kullanici hesaplari icerir; KVKK geregi guvenli yoldan tasiyin.
param([switch]$Videolu, [string]$Hedef = '', [switch]$VeriYok)      # -VeriYok: yalniz program ve Python (tasima_paketi.ps1 kullanir)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$kok = if ($Hedef) { $Hedef } else { Join-Path (Split-Path $PSScriptRoot -Parent) 'FaceID_IIS' }
if (Test-Path -LiteralPath $kok) {          # var olan hicbir sey silinmez: eskisi yeniden adlandirilir
    $eski = "${kok}_onceki_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
    Rename-Item -LiteralPath $kok -NewName (Split-Path $eski -Leaf)
    Write-Output "Onceki klasor saklandi: $eski"
}
New-Item -ItemType Directory $kok | Out-Null
# klasoru yalniz bu hesap, yoneticiler ve Windows okuyabilsin (Masaustu izinlerini devralmasin); kopyalaninca hedefin izinleri gecerli olur
icacls $kok /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "$([Security.Principal.WindowsIdentity]::GetCurrent().Name):(OI)(CI)F" /q | Out-Null
if ($LASTEXITCODE) { throw 'klasor izinleri ayarlanamadi' }

function Kopya($kaynak, $yer, [string[]]$ek = @()) {
    if (-not (Test-Path -LiteralPath $kaynak)) { return }
    robocopy $kaynak $yer /E /MT:8 /R:2 /W:1 /NFL /NDL /NJH /NJS /NP @ek | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "kopyalanamadi: $kaynak (robocopy $LASTEXITCODE)" }
}

# ---- program
Get-ChildItem -File | Where-Object { $_.Extension -in '.py', '.html', '.txt', '.md', '.ico' -or
        $_.Name -in 'web.config', 'iis_kurulum.ps1', 'KURULUM.cmd', 'ac.ps1' } | Copy-Item -Destination $kok
Kopya 'kurulum_dosyalari' "$kok\kurulum_dosyalari"
New-Item -ItemType Directory "$kok\models" | Out-Null
Get-ChildItem models -File -Filter *.onnx | Copy-Item -Destination "$kok\models"

# ---- Python: kurulu Python'un calisan kismi + yalniz FaceID'nin kullandigi paketler
$vpy = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $vpy)) { throw 'once kurulum.ps1 calistirin (.venv yok)' }
$py = (& $vpy -c "import sys; print(sys.base_prefix)").Trim()
$paket = (& $vpy -c "import numpy, os; print(os.path.dirname(os.path.dirname(numpy.__file__)))").Trim()
New-Item -ItemType Directory "$kok\python" | Out-Null
foreach ($f in 'python.exe', 'python3.dll', (Split-Path (Get-ChildItem $py -Filter 'python3??.dll' | Select-Object -First 1).FullName -Leaf), 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt') { Copy-Item (Join-Path $py $f) "$kok\python" }
foreach ($f in 'msvcp140.dll', 'msvcp140_1.dll') { Copy-Item (Join-Path $env:windir "System32\$f") "$kok\python" }     # onnxruntime ister; temiz sunucuda olmayabilir
Kopya "$py\DLLs" "$kok\python\DLLs"
Kopya "$py\Lib" "$kok\python\Lib" @('/XD', "$py\Lib\site-packages", "$py\Lib\test", 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'lib2to3', '__pycache__')
foreach ($p in 'cv2', 'numpy', 'numpy.libs', 'onnxruntime', 'google', 'flatbuffers', 'packaging') { Kopya "$paket\$p" "$kok\python\Lib\site-packages\$p" @('/XD', '__pycache__') }
Get-ChildItem $paket -Directory -Filter *.dist-info | Where-Object { $_.Name -match '^(opencv_python|numpy|onnxruntime|protobuf|flatbuffers|packaging)-' } |
    ForEach-Object { Kopya $_.FullName "$kok\python\Lib\site-packages\$($_.Name)" }

# ---- veri: kisiler, yuz ornekleri, cihaz listesi, yetkiler, saatler, gecis kayitlari, kullanici hesaplari
if (-not $VeriYok) {
foreach ($d in 'data\kayitli', 'data\tani', 'data\canli\imza', 'data\canli\yuz') { Kopya $d "$kok\$d" }
if ($Videolu) { Kopya 'data\canli\klip' "$kok\data\canli\klip" }
foreach ($d in 'data\log', 'data\canli', 'data\sablon', 'data\tani', 'data\kayitli', 'guvenlik') { New-Item -ItemType Directory -Force "$kok\$d" | Out-Null }
foreach ($f in 'cihazlar.json', 'luxriot_sunucular.json', 'yetki.json', 'gruplar.json', 'takvim.json') {
    if (Test-Path "data\$f") { Copy-Item "data\$f" "$kok\data\$f" }
}
Get-ChildItem data\sablon -File -Filter *.json -ErrorAction SilentlyContinue | Copy-Item -Destination "$kok\data\sablon"
Get-ChildItem data\canli -File -Filter *.json -ErrorAction SilentlyContinue | Copy-Item -Destination "$kok\data\canli"
if (Test-Path guvenlik\yoneticiler.json) { Copy-Item guvenlik\yoneticiler.json "$kok\guvenlik" }      # sifreler degil, geri cevrilemeyen ozetleri
}

$t = & "$kok\python\python.exe" -s -c "import cv2, numpy, onnxruntime; print('Python ve paketler calisiyor')"
if ($LASTEXITCODE) { throw 'klasordeki Python calismadi' }
Write-Output $t
$b = Get-ChildItem -LiteralPath $kok -Recurse -File -Force | Measure-Object Length -Sum
Write-Output ("Hazir: {0} ({1:N0} MB, {2:N0} dosya)" -f $kok, ($b.Sum / 1MB), $b.Count)
Write-Output 'Bu klasoru sunucuya kopyalayin; sonraki adimlar icindeki IIS_KURULUM.md dosyasinda.'
