# FaceID tek tik kurulum (Windows 10/11, sunucu). KURULUM.cmd calistirir. Internet, Python, IIS gerekmez.
#   -Deneme : yonetici olmadan, -Hedef klasorune, gorev ve kisayol olusturmadan (gelistirme denemesi)
param([string]$Hedef = 'C:\FaceID', [switch]$Deneme, [switch]$Yukseltildi)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$burasi = $PSScriptRoot
$gorevAd = 'FaceID'
$LS = 'S-1-5-19'                      # LOCAL SERVICE: dusuk yetkili Windows hesabi, oturum acilmadan da calisir
if (-not ('FaceIDKutu' -as [type])) { Add-Type -AssemblyName System.Windows.Forms }
function Kutu($m, $dugme = 'OK', $simge = 'Information') {
    [string][Windows.Forms.MessageBox]::Show($m, 'FaceID Kurulum', $dugme, $simge, 'Button1', 'DefaultDesktopOnly') }
function Adim($m) { Write-Host "`n=== $m" -ForegroundColor Cyan }

if (-not $Deneme) {
    $ben = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $ben.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        $surucu = [IO.Path]::GetPathRoot($burasi)
        if ($surucu.StartsWith('\\') -or (New-Object IO.DriveInfo($surucu)).DriveType -eq 'Network') {
            [void](Kutu "Bu klasor agda duruyor.`n`nOnce klasorun tamamini bu bilgisayara (or. Masaustune) kopyalayin, sonra KURULUM dosyasini oradan acin." 'OK' 'Warning'); exit 0
        }
        try { Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Yukseltildi" } catch {
            [void](Kutu 'Kurulum icin yonetici onayi gerekiyor. KURULUM dosyasini yeniden acip "Evet" deyin.' 'OK' 'Warning') }
        exit 0
    }
}

$gunluk = Join-Path $env:TEMP 'faceid_kurulum.log'
try { Start-Transcript -Path $gunluk -Force | Out-Null } catch {}
try {
    if (-not [Environment]::Is64BitOperatingSystem) { throw '64 bit Windows gerekli.' }
    $paket = Join-Path $burasi 'faceid.tar'
    $aktarma = Join-Path $burasi 'aktarma.json'
    $isaret = Join-Path $Hedef 'kurulum.json'
    $onarim = (Test-Path $isaret) -and -not (Test-Path $aktarma)       # kurulu ve bilgiler alinmis: veriye dokunma, yalniz gorevi yenile

    $kapi = 'aynen'
    if (-not $onarim) {
        Adim 'Paket denetleniyor (birkac dakika surebilir)'
        foreach ($f in $paket, $aktarma, "$burasi\faceid.sha256") { if (-not (Test-Path $f)) { throw "Eksik dosya: $f`nKlasorun TAMAMINI kopyalayin." } }
        $kok = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($Hedef))
        $gerek = (Get-Item $paket).Length * 1.5
        if ((New-Object IO.DriveInfo($kok)).AvailableFreeSpace -lt $gerek) { throw ("{0} surucusunde en az {1:N0} GB bos yer gerekli." -f $kok, [Math]::Ceiling($gerek / 1GB)) }
        if (-not $Deneme) {
            $c = Kutu "Eski bilgisayardaki FaceID kapatildi mi?`n`nEvet: kapilar bugunku gibi otomatik acilir.`nHayir: FaceID DENEME modunda kurulur; kisileri tanir ama kapi acmaz. Eskisini kapatinca Canli sayfasindan Aktif yaparsiniz." 'YesNoCancel' 'Question'
            if ($c -eq 'Cancel') { Write-Host 'Vazgecildi.'; exit 0 }
            if ($c -eq 'No') { $kapi = 'deneme' }
        } else { $kapi = 'deneme' }
        if ((Get-FileHash $paket -Algorithm SHA256).Hash -ne (Get-Content "$burasi\faceid.sha256" -Raw).Trim()) { throw 'Paket eksik ya da bozuk kopyalanmis. Klasoru yeniden kopyalayin.' }
        Write-Host 'Paket saglam.'
    }

    if (-not $Deneme) {
        Adim 'Calisan FaceID durduruluyor'
        if (Get-ScheduledTask -TaskName $gorevAd -ErrorAction SilentlyContinue) { Disable-ScheduledTask -TaskName $gorevAd | Out-Null; Stop-ScheduledTask -TaskName $gorevAd }
    }
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.ExecutablePath -eq (Join-Path $Hedef 'python\python.exe') } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 2

    if (-not $onarim) {
        if (Test-Path -LiteralPath $Hedef) {              # hicbir sey silinmez
            $yan = "$(Split-Path $Hedef -Leaf)_onceki_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
            Rename-Item -LiteralPath $Hedef -NewName $yan
            Write-Host "Onceki klasor saklandi: $yan"
        }
        Adim "Dosyalar yerlestiriliyor: $Hedef (birkac dakika surer)"
        foreach ($d in '', 'data', 'guvenlik') { New-Item -ItemType Directory -Force (Join-Path $Hedef $d) | Out-Null }
        if (-not $Deneme) {                               # yuz verisi: yalniz yoneticiler ve FaceID'nin hesabi okuyabilir
            icacls $Hedef /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' "*${LS}:(OI)(CI)RX" /q | Out-Null
            if ($LASTEXITCODE) { throw 'klasor izinleri ayarlanamadi' }
            foreach ($d in 'data', 'guvenlik') { icacls (Join-Path $Hedef $d) /grant "*${LS}:(OI)(CI)M" /q | Out-Null; if ($LASTEXITCODE) { throw 'klasor izinleri ayarlanamadi' } }
        }
        & "$env:windir\System32\tar.exe" -xf $paket -C $Hedef
        if ($LASTEXITCODE) { throw 'Dosyalar acilamadi.' }
        $utf8 = New-Object Text.UTF8Encoding($false)
        if ($kapi -eq 'deneme') {
            $y = Join-Path $Hedef 'data\kapi\ayar.json'
            if (Test-Path $y) { $t = [IO.File]::ReadAllText($y, $utf8); [IO.File]::WriteAllText($y, ($t -replace '("mod"\s*:\s*)"[a-z]+"', '$1"deneme"'), $utf8) }
        }
        Copy-Item $aktarma (Join-Path $Hedef 'guvenlik\aktarma.json')
        [IO.File]::WriteAllText($isaret, (@{ kurulum = (Get-Date -Format s) } | ConvertTo-Json), $utf8)
    }

    # port baska programdaysa bos olan bir sonrakine gec
    $envYol = Join-Path $Hedef '.env'
    $utf8 = New-Object Text.UTF8Encoding($false)
    $metin = [IO.File]::ReadAllText($envYol, $utf8)
    $port = if ($metin -match '(?m)^FACEID_PORT=(\d+)') { [int]$Matches[1] } else { 8770 }
    $dolu = @([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() | ForEach-Object Port)
    $ilk = $port
    while ($dolu -contains $port) { $port++ }
    if ($port -ne $ilk) {
        $metin = if ($metin -match '(?m)^FACEID_PORT=') { $metin -replace '(?m)^FACEID_PORT=\d+', "FACEID_PORT=$port" } else { "FACEID_PORT=$port`r`n$metin" }
        [IO.File]::WriteAllText($envYol, $metin, $utf8)
        Write-Host "$ilk numarali kapi (port) dolu; FaceID $port kullanacak"
    }

    Adim 'FaceID baslatiliyor'
    $py = Join-Path $Hedef 'python\python.exe'
    & $py -s -c "import cv2, numpy, onnxruntime"
    if ($LASTEXITCODE) { throw 'Goruntu kitapligi bu bilgisayarda acilamadi.' }
    & $py -m compileall -q -l $Hedef | Out-Null
    if ($Deneme) {        # denemede kameralara ve kapilara baglanmasin: ana anahtar kapali
        New-Item -ItemType Directory -Force (Join-Path $Hedef 'data\canli') | Out-Null
        $y = Join-Path $Hedef 'data\canli\ayar.json'; $t = if (Test-Path $y) { [IO.File]::ReadAllText($y, $utf8) } else { '{"sistem_acik": true}' }
        [IO.File]::WriteAllText($y, ($t -replace '("sistem_acik"\s*:\s*)true', '$1false'), $utf8)
        Start-Process $py -ArgumentList '-X utf8 basla.py' -WorkingDirectory $Hedef -WindowStyle Hidden }
    else {
        $e = New-ScheduledTaskAction -Execute $py -Argument '-X utf8 basla.py' -WorkingDirectory $Hedef
        # acilista (oturum acilmadan) baslar; ayrica her dakika denetlenir: calisiyorsa ikinci kopya acilmaz (IgnoreNew)
        $t = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)))
        $a = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew `
             -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -Priority 5
        $k = New-ScheduledTaskPrincipal -UserId $LS -LogonType ServiceAccount -RunLevel Limited
        Register-ScheduledTask -TaskName $gorevAd -Description 'FaceID yuz tanima ve kapi sistemi; bilgisayar acilinca baslar' -Action $e -Trigger $t -Settings $a -Principal $k -Force | Out-Null
        Start-ScheduledTask -TaskName $gorevAd
    }
    $adres = "http://127.0.0.1:$port/"
    $son = (Get-Date).AddMinutes(5); $acik = $false
    while (-not $acik -and (Get-Date) -lt $son) {
        Start-Sleep 2
        try { $acik = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "${adres}api/saglik").StatusCode -eq 200 } catch {}
    }
    if (-not $acik) { throw "FaceID acilmadi. Ayrinti: $Hedef\data\log\galeri_hata.log ve basla.log" }

    $not = ''
    if (-not $onarim) {
        $s = Get-Content (Join-Path $Hedef 'data\log\kurulum_sonuc.json') -Raw -Encoding UTF8 | ConvertFrom-Json
        if (-not $s.tamam) { throw "Kamera ve sunucu bilgileri aktarilamadi: $($s.hata)" }
        if (-not $Deneme) { Remove-Item $aktarma -Force }         # sifreler artik yalniz bu bilgisayarda, Windows korumasiyla
        foreach ($u in $s.ulasim) { Write-Host ("  {0}: {1}" -f $u.ad, $(if ($u.tamam) { 'ulasiliyor' } else { 'ULASILAMIYOR' })) }
        $yok = @($s.ulasim | Where-Object { -not $_.tamam } | ForEach-Object { $_.ad })
        if ($yok.Count) { $not += "`n`nBu bilgisayardan ulasilamayan cihazlar (ag izni gerekebilir):`n- " + ($yok -join "`n- ") }
        if ($kapi -eq 'deneme') { $not += "`n`nKapi DENEME modunda." }
    }
    if (-not $Deneme) {
        [IO.File]::WriteAllText((Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'FaceID.url'), "[InternetShortcut]`r`nURL=$adres`r`nIconIndex=0`r`nIconFile=$env:ProgramData\FaceID\faceid.ico`r`n")
        New-Item -ItemType Directory -Force "$env:ProgramData\FaceID" | Out-Null
        Copy-Item (Join-Path $Hedef 'faceid.ico') "$env:ProgramData\FaceID\faceid.ico" -Force
        Start-Process explorer.exe $adres
        [void](Kutu "FaceID kuruldu ve calisiyor.`n`nAdres: $adres (masaustunde FaceID kisayolu var)`nAyni kullanici adi ve sifrenizle girin. Bilgisayar acilinca kendiliginden baslar.$not" 'OK' $(if ($not) { 'Warning' } else { 'Information' }))
    }
    Write-Host "`nKURULUM BITTI: $adres"
} catch {
    Write-Host "`nHATA: $($_.Exception.Message)" -ForegroundColor Red
    if (-not $Deneme) { [void](Kutu "Kurulum tamamlanamadi.`n`n$($_.Exception.Message)`n`nGunluk: $gunluk" 'OK' 'Error') }
    exit 1
} finally { try { Stop-Transcript | Out-Null } catch {} }
