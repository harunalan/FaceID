# FaceID'yi TUM gecmisiyle baska bir Windows bilgisayara tasimak icin tek tik kurulum klasoru hazirlar:
#   powershell -ExecutionPolicy Bypass -File tasima_paketi.ps1                -> bu klasorun yaninda FaceID_KURULUM
#   powershell -ExecutionPolicy Bypass -File tasima_paketi.ps1 -EskiyiKapat   -> once buradaki FaceID'yi kapatir (son gecis de tasinir)
# DIKKAT: klasorde yuz verisi ve cihaz sifreleri (dosyalar\aktarma.json ve arsivdeki .env, ACIK yazi) vardir. Kurulumdan sonra klasor silinmelidir.
param([switch]$EskiyiKapat, [string]$Hedef = '')
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$kok = if ($Hedef) { $Hedef } else { Join-Path (Split-Path $PSScriptRoot -Parent) 'FaceID_KURULUM' }
if ($EskiyiKapat) {
    # yalniz bu klasorun gorevi ve islemleri (baska klasordeki FaceID'ye dokunulmaz)
    $gorev = @(Get-ScheduledTask -TaskName 'FaceID Bekci*' -ErrorAction SilentlyContinue | Where-Object { (($_.Actions | ForEach-Object { "$($_.Arguments)" }) -join ' ') -like "*$PSScriptRoot\izle.vbs*" })
    $gorev | Disable-ScheduledTask | Out-Null
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*$PSScriptRoot\galeri.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 3
    Write-Output 'Buradaki FaceID kapatildi; kendiliginden yeniden baslamaz. Geri acmak: Gorev Zamanlayici > FaceID Bekci > Etkinlestir'
}
if (Test-Path -LiteralPath $kok) {
    if (-not (Test-Path "$kok\dosyalar\kur.ps1")) { throw "$kok baska bir klasor; dokunulmadi." }
    Remove-Item -LiteralPath $kok -Recurse -Force          # yalniz bu betigin onceki paketi
}
if (-not (Test-Path guvenlik\yoneticiler.json)) { throw 'Once kurulum.ps1 ile FaceID kurulmali (yonetici hesabi yok).' }
$gecici = "${kok}_hazirlaniyor"
if (Test-Path -LiteralPath $gecici) { Remove-Item -LiteralPath $gecici -Recurse -Force }
& "$PSScriptRoot\paketle.ps1" -VeriYok -Hedef $gecici | Select-Object -SkipLast 1
foreach ($f in 'web.config', 'iis_kurulum.ps1', 'KURULUM.cmd', 'ac.ps1', 'IIS_KURULUM.md', 'kurulum_dosyalari') { if (Test-Path "$gecici\$f") { Remove-Item "$gecici\$f" -Recurse -Force } }
Copy-Item tasima\basla.py $gecici

# ---- veri: degisebilen dosyalarin once kopyasi alinir; on binlerce video karesi dogrudan arsive girer
robocopy data "$gecici\data" /E /MT:8 /R:3 /W:1 /NFL /NDL /NJH /NJS /NP /XD "$PSScriptRoot\data\eski" "$PSScriptRoot\data\canli\klip" /XF galeri.log galeri_hata.log calisiyor.kilit galeri.pid iis.json | Out-Null
if ($LASTEXITCODE -ge 8) { throw 'veri kopyalanamadi' }
New-Item -ItemType Directory -Force "$gecici\guvenlik" | Out-Null
Copy-Item guvenlik\yoneticiler.json "$gecici\guvenlik"
New-Item -ItemType Directory -Force "$kok\dosyalar" | Out-Null
icacls $kok /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "$([Security.Principal.WindowsIdentity]::GetCurrent().Name):(OI)(CI)F" /q | Out-Null
if ($LASTEXITCODE) { throw 'klasor izinleri ayarlanamadi' }
@'
import json, sys
from pathlib import Path
import ayarlar, kamera_sifre
gecici, cikti = Path(sys.argv[1]), Path(sys.argv[2])
kayit = {k: kamera_sifre.al(k) for k in kamera_sifre._oku()}
sistem = kayit.setdefault("sistem", {})
satirlar = []
for s in (ayarlar.ENV.read_text(encoding="utf-8").splitlines() if ayarlar.ENV.exists() else []):
    k, _, v = s.partition("=")
    if k.strip() in ayarlar.GUVENLI and not s.strip().startswith("#"):
        if v.strip():
            sistem.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        s = k + "="
    elif k.strip() == "FACEID_DINLE":             # ag erisimi (sertifika yollari) yeni bilgisayarda yeniden ayarlanir
        s = "FACEID_DINLE=127.0.0.1"
    elif k.strip() in ("FACEID_TLS_SERTIFIKA", "FACEID_TLS_ANAHTAR"):
        s = k + "="
    satirlar.append(s)
(gecici / ".env").write_text("\n".join(satirlar) + "\n", encoding="utf-8")
cikti.write_text(json.dumps(kayit, ensure_ascii=False), encoding="utf-8")
print(f"cihaz bilgileri: {len(kayit)} kayit")
'@ | & "$gecici\python\python.exe" -X utf8 -c "import sys; sys.path.insert(0, '.'); exec(sys.stdin.read())" $gecici "$kok\dosyalar\aktarma.json"
if ($LASTEXITCODE) { throw 'cihaz bilgileri okunamadi' }

New-Item -ItemType Directory -Force data\canli\klip | Out-Null
$tar = "$kok\dosyalar\faceid.tar"
foreach ($n in 1..3) {      # calisirken suresi dolan bir video silinirse yeniden dene
    & "$env:windir\System32\tar.exe" -cf $tar -C $gecici . -C $PSScriptRoot data/canli/klip
    if (-not $LASTEXITCODE) { break }
    if ($n -eq 3) { throw 'arsiv olusturulamadi' }
}
(Get-FileHash $tar -Algorithm SHA256).Hash | Out-File "$kok\dosyalar\faceid.sha256" -Encoding ascii
Copy-Item tasima\kur.ps1 "$kok\dosyalar"
Copy-Item tasima\KURULUM.cmd $kok
Remove-Item -LiteralPath $gecici -Recurse -Force
Write-Output ("Hazir: {0} ({1:N1} GB). Klasorun tamamini yeni bilgisayara kopyalayip KURULUM dosyasina cift tiklayin." -f $kok, ((Get-Item $tar).Length / 1GB))
