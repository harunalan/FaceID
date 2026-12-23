# FaceID'yi bu bilgisayara kurar. Klasorde calistirin:
#   powershell -ExecutionPolicy Bypass -File kurulum.ps1
# 1) Python kontrolu  2) .venv + paketler  3) modeller (~297 MB)  4) .env ve kamera adresi  5) kamera denemesi
# 6) ilk yonetici  7) otomatik baslatma gorevi  8) baslatma.   Yeniden calistirmak zararsizdir.
#   -GorevYok : bilgisayar acilinca otomatik baslamasin (gorev ve masaustu kisayolu olusturulmaz)
param([switch]$GorevYok)
Set-Location $PSScriptRoot
$ErrorActionPreference = 'Stop'
$env:PYTHONIOENCODING = 'utf-8'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
function Adim($m) { Write-Output "`n=== $m" }

Adim 'Python'
$vpy = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $vpy)) {
    $py = $null
    foreach ($aday in @('py -3.11', 'py -3.12', 'py -3', 'python')) {
        try { $v = & cmd /c "$aday --version 2>&1"; if ($v -match 'Python 3\.(\d+)' -and [int]$Matches[1] -ge 10) { $py = $aday; Write-Output "$aday -> $v"; break } } catch {}
    }
    if (-not $py) { throw 'Python 3.10+ bulunamadi. https://www.python.org/downloads/ adresinden Python 3.11 kurup tekrar deneyin.' }
    & cmd /c "$py -m venv .venv"
    if ($LASTEXITCODE) { throw '.venv olusturulamadi' }
}

Adim 'Paketler'
& $vpy -m pip install --disable-pip-version-check -q --use-feature=truststore -r requirements.txt
if ($LASTEXITCODE) { throw 'paketler kurulamadi (internet / vekil sunucu ayarlarini kontrol edin)' }
Write-Output 'paketler tamam'

Adim 'Modeller'
& $vpy modelleri_indir.py
if ($LASTEXITCODE) { throw 'modeller indirilemedi (yukaridaki HATA satirina bakin)' }

Adim '.env ayar dosyasi'
$utf8 = New-Object Text.UTF8Encoding($false)
$envYol = Join-Path $PSScriptRoot '.env'
if (-not (Test-Path $envYol)) { Copy-Item .env.ornek $envYol; Write-Output '.env olusturuldu' }
$metin = [IO.File]::ReadAllText($envYol, $utf8)
if ($metin -notmatch '(?m)^KAMERA_KAYNAK=[ \t]*\S') {
    Write-Output 'Kamera adresi. Ornekler:'
    Write-Output '  IP kamera : rtsp://kullanici:sifre@192.168.1.20:554/stream1'
    Write-Output '  USB kamera: usb:0'
    $k = (Read-Host 'Kamera adresi').Trim()
    if (-not $k) { throw '.env dosyasinda KAMERA_KAYNAK bos. Doldurup tekrar calistirin.' }
    $metin = [regex]::Replace($metin, '(?m)^KAMERA_KAYNAK=[^\r\n]*', { param($m) "KAMERA_KAYNAK=$k" })
    [IO.File]::WriteAllText($envYol, $metin, $utf8)
}

Adim 'Ayar ve kamera denemesi'
& $vpy kontrol.py --ag
if ($LASTEXITCODE) { throw 'dogrulama basarisiz (yukaridaki SORUNLAR listesine bakin, .env duzeltip tekrar calistirin)' }

if (-not (Test-Path guvenlik\yoneticiler.json)) {
    Adim 'Ilk yonetici (arayuze giris icin)'
    $ad = (Read-Host 'Yonetici kullanici adi (3-32 karakter)').Trim()
    & $vpy yonetici.py ekle $ad
    if ($LASTEXITCODE) { throw 'yonetici eklenemedi; kurulum.ps1 dosyasini tekrar calistirin' }
}

if (-not $GorevYok) {
    Adim 'Otomatik baslatma gorevi ve kisayol'
    # bu bilgisayarda baska bir klasorde FaceID kuruluysa onun gorevinin uzerine yazma
    $gorev = 'FaceID Bekci'
    $var = Get-ScheduledTask -TaskName $gorev -ErrorAction SilentlyContinue
    if ($var -and (($var.Actions | ForEach-Object { "$($_.Arguments)" }) -join ' ') -notlike "*$PSScriptRoot\izle.vbs*") { $gorev = "FaceID Bekci ($(Split-Path $PSScriptRoot -Leaf))" }
    $eylem = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('"{0}\izle.vbs"' -f $PSScriptRoot) -WorkingDirectory $PSScriptRoot
    $t1 = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
    $ayar = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    $kim = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $gorev -Description "FaceID ($PSScriptRoot) calismiyorsa baslatir" -Action $eylem -Trigger $t1, $t2 -Settings $ayar -Principal $kim -Force | Out-Null
    Write-Output "gorev kaydedildi: $gorev"
    & (Join-Path $PSScriptRoot 'kisayol_olustur.ps1') -Masaustu
}

Adim 'Baslatma'
$global:LASTEXITCODE = 0
& (Join-Path $PSScriptRoot 'baslat.ps1')
if ($LASTEXITCODE) { throw 'FaceID baslatilamadi (ayrinti yukarida)' }
Write-Output "`nKurulum bitti. Yukaridaki adresi tarayicida acip yonetici hesabinizla girin."
Write-Output "Kapi modu DENEME'dir (kapi acilmaz); kapi basinda deneyip Canli sayfasindan Aktif yapin."
