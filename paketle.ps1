# FaceID'yi baska bir bilgisayara tasimak icin tek bir zip olusturur (proje klasorunun bir ust klasorune):
#   powershell -ExecutionPolicy Bypass -File paketle.ps1            -> kod + modeller + kisiler/galeri + yetkiler/gruplar/saatler + sablon havuzu + canli kayitlar
#   powershell -ExecutionPolicy Bypass -File paketle.ps1 -VideoYok  -> gecis videolari haric (daha kucuk)
# PAKETE GIRMEZ: .env (sifreler; yeni yerde .env.ornek'ten doldurulur), .venv, data\log,
# kapi gunlugu ve kapi modu (yeni kurulum DENEME modunda baslar).
# DIKKAT: paket yuz fotograflari ve yuz imzalari (biyometrik veri) icerir; KVKK geregi sadece guvenli yoldan tasiyin.
param([switch]$VideoYok)
Set-Location $PSScriptRoot
$zaman = Get-Date -Format 'yyyyMMdd_HHmm'
$hedef = Join-Path (Split-Path $PSScriptRoot -Parent) "FaceID_paket_$zaman.zip"
$gecici = Join-Path $env:TEMP "FaceID_paket_$zaman"
if (Test-Path $gecici) { Remove-Item -LiteralPath $gecici -Recurse -Force }
$kok = Join-Path $gecici 'FaceID'
New-Item -ItemType Directory -Force $kok | Out-Null

# kod ve betikler
Get-ChildItem -File | Where-Object { $_.Extension -in '.py', '.html', '.ps1', '.vbs', '.txt', '.md', '.ico' -or $_.Name -in '.env.ornek', 'web.config' } |
    Copy-Item -Destination $kok
# IIS kurulumu icin HttpPlatformHandler (internetsiz sunucuda iis_kurulum.ps1 bunu kullanir)
if (Test-Path kurulum_dosyalari) { Copy-Item kurulum_dosyalari -Destination "$kok\kurulum_dosyalari" -Recurse }
# modeller
New-Item -ItemType Directory -Force "$kok\models" | Out-Null
Get-ChildItem models -File -Filter *.onnx | Copy-Item -Destination "$kok\models"
# veri: kisiler/isaretler, galeri, canli kayitlar
foreach ($d in 'data\kayitli', 'data\tani') { if (Test-Path $d) { Copy-Item $d -Destination "$kok\$d" -Recurse } }
# ek kameralar / elle acilan kapilar (Cihazlar sayfasi), kapi yetkileri, erisim gruplari, calisma saatleri
New-Item -ItemType Directory -Force "$kok\data" | Out-Null
foreach ($f in 'cihazlar.json', 'yetki.json', 'gruplar.json', 'takvim.json') {
    if (Test-Path "data\$f") { Copy-Item "data\$f" -Destination "$kok\data\$f" }
}
# yuz sablon havuzu (kisi basina capa + guncel ornekler; yoksa yeni yerde sifirdan kurulur ve ogrenilenler kaybolur)
if (Test-Path data\sablon) {
    New-Item -ItemType Directory -Force "$kok\data\sablon" | Out-Null
    Get-ChildItem data\sablon -File -Filter *.json | Copy-Item -Destination "$kok\data\sablon"
}
New-Item -ItemType Directory -Force "$kok\data\canli" | Out-Null
Get-ChildItem data\canli -File | Copy-Item -Destination "$kok\data\canli"
foreach ($d in 'imza', 'yuz') { if (Test-Path "data\canli\$d") { Copy-Item "data\canli\$d" -Destination "$kok\data\canli\$d" -Recurse } }
if (-not $VideoYok -and (Test-Path data\canli\klip)) { Copy-Item data\canli\klip -Destination "$kok\data\canli\klip" -Recurse }
Get-ChildItem $kok -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force

Compress-Archive -Path $kok -DestinationPath $hedef -Force
Remove-Item -LiteralPath $gecici -Recurse -Force
$b = (Get-Item $hedef).Length / 1MB
Write-Output ("Paket hazir: {0} ({1:N0} MB)" -f $hedef, $b)
Write-Output "Yeni bilgisayarda: zip'i acin. IIS ile: IIS_KURULUM.md (site olustur + iis_kurulum.ps1). IIS'siz: 'powershell -ExecutionPolicy Bypass -File kurulum.ps1'."
