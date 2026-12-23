# FaceID'yi IIS altinda calisacak sekilde TEK SEFERLIK hazirlar. Ayrinti: IIS_KURULUM.md
#
#   1) Klasoru sunucuya kopyalayin (or. C:\inetpub\FaceID).
#   2) IIS Manager > Sites > Add Website: Site name, Physical path = bu klasor, Binding: https (ya da http) + Host name
#      (or. faceid.example.com) + sertifika.
#   3) Bu dosyaya sag tik > "PowerShell ile calistir" (ya da: powershell -ExecutionPolicy Bypass -File iis_kurulum.ps1)
#
# Yaptiklari: IIS ozellikleri + HttpPlatformHandler, Python ortami (.venv) ve paketler, .env kontrolu ve alan adi
# (FACEID_ADRES), uygulama havuzu (hep acik, bosta kapanmaz, geri donusum yok, ust uste binmez), klasor izinleri,
# eski baslatma yontemlerinin (FaceID Bekci gorevi, baslat.ps1 ile acilmis kopya) kapatilmasi, saglik kontrolu.
# Tekrar calistirmak zararsizdir (ayarlari yeniden uygular).
param([string]$Site = '')

Set-Location $PSScriptRoot
$kok = (Resolve-Path $PSScriptRoot).Path.TrimEnd('\')

# ---- yonetici yetkisi (IIS ayarlari icin gerekli): yoksa kendini yonetici olarak yeniden acar
$yonetici = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $yonetici) {
    $arg = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-File', "`"$PSCommandPath`"")
    if ($Site) { $arg += @('-Site', "`"$Site`"") }
    Start-Process powershell -Verb RunAs -ArgumentList $arg
    exit
}

$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force data\log | Out-Null
Start-Transcript -Path (Join-Path $kok 'data\log\iis_kurulum.log') -Force | Out-Null
function Adim($m) { Write-Output "`n=== $m" }
function Dur($m) { Write-Output "`nDURDU: $m"; Stop-Transcript | Out-Null; exit 1 }
$inetsrv = Join-Path $env:windir 'System32\inetsrv'
$appcmd = Join-Path $inetsrv 'appcmd.exe'

try {
# ------------------------------------------------------------------ 1) IIS ozellikleri
Adim 'IIS ozellikleri'
$gerekli = (Test-Path $appcmd) -and (Test-Path (Join-Path $inetsrv 'warmup.dll'))
if ($gerekli) {
    Write-Output 'IIS ve Application Initialization kurulu'
} else {
    $sunucu = (Get-CimInstance Win32_OperatingSystem).ProductType -ne 1
    if ($sunucu) {
        Install-WindowsFeature Web-Server, Web-Http-Errors, Web-Http-Logging, Web-Filtering, Web-AppInit, Web-Mgmt-Console | Out-Null
    } else {
        Enable-WindowsOptionalFeature -Online -All -NoRestart -FeatureName IIS-WebServerRole, IIS-WebServer, IIS-CommonHttpFeatures, `
            IIS-HttpErrors, IIS-RequestFiltering, IIS-HttpLogging, IIS-ApplicationInit, IIS-ManagementConsole | Out-Null
    }
    Write-Output 'IIS ozellikleri kuruldu'
}

# ------------------------------------------------------------------ 2) HttpPlatformHandler
Adim 'HttpPlatformHandler (IIS, Python uygulamasini bununla calistirir)'
if (Test-Path (Join-Path $inetsrv 'httpPlatformHandler.dll')) {
    Write-Output 'kurulu'
} else {
    $msi = Join-Path $kok 'kurulum_dosyalari\httpPlatformHandler_amd64.msi'
    if (-not (Test-Path $msi)) {
        New-Item -ItemType Directory -Force (Split-Path $msi) | Out-Null
        Write-Output 'Microsoft sitesinden indiriliyor (go.microsoft.com/fwlink/?LinkId=690721) ...'
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        try { Invoke-WebRequest -UseBasicParsing 'https://go.microsoft.com/fwlink/?LinkId=690721' -OutFile $msi }
        catch { Dur "HttpPlatformHandler indirilemedi. Internete acik bir bilgisayarda 'HttpPlatformHandler v1.2 x64' indirip $msi olarak koyun ve tekrar calistirin." }
    }
    $imza = Get-AuthenticodeSignature $msi
    if ($imza.Status -ne 'Valid' -or $imza.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') {
        Remove-Item $msi -Force
        Dur 'HttpPlatformHandler dosyasinin Microsoft imzasi gecersiz; dosya silindi.'
    }
    $p = Start-Process msiexec.exe -ArgumentList '/i', "`"$msi`"", '/qn', '/norestart' -Wait -PassThru
    if ($p.ExitCode -notin 0, 3010) { Dur "HttpPlatformHandler kurulamadi (msiexec kodu $($p.ExitCode))" }
    Write-Output 'kuruldu'
}

# ------------------------------------------------------------------ 3) IIS sitesi (Physical path = bu klasor)
Adim 'IIS sitesi'
Add-Type -Path (Join-Path $inetsrv 'Microsoft.Web.Administration.dll')
$sm = New-Object Microsoft.Web.Administration.ServerManager
$siteler = @($sm.Sites | Where-Object {
    $a = $_.Applications['/']
    if ($Site) { $_.Name -eq $Site } else { $a -and ([Environment]::ExpandEnvironmentVariables($a.VirtualDirectories['/'].PhysicalPath).TrimEnd('\') -ieq $kok) }
})
if ($siteler.Count -eq 0) { Dur "Physical path'i $kok olan IIS sitesi yok. Once IIS Manager'da siteyi olusturun (Add Website), sonra tekrar calistirin." }
if ($siteler.Count -gt 1) { Dur ("Bu klasoru kullanan birden cok site var: {0}. Hangisi oldugunu -Site <ad> ile verin." -f (($siteler | ForEach-Object Name) -join ', ')) }
$siteAd = $siteler[0].Name
$havuz = $siteler[0].Applications['/'].ApplicationPoolName
Write-Output "site: $siteAd  uygulama havuzu: $havuz"
$baglar = @($siteler[0].Bindings | Where-Object { $_.Protocol -in 'http', 'https' } | ForEach-Object {
    $p = $_.BindingInformation.Split(':')
    [pscustomobject]@{ Protokol = $_.Protocol; Ip = $p[0]; Port = $p[1]; Ad = ($p[2..($p.Count - 1)] -join ':').ToLower() } })
$adresler = @()
$https = $false
foreach ($b in $baglar) {
    if ($b.Protokol -eq 'https') { $https = $true }
    Write-Output ("  baglama: {0}://{1}:{2}" -f $b.Protokol, $(if ($b.Ad) { $b.Ad } else { '*' }), $b.Port)
    if (-not $b.Ad) { continue }
    $a = if (($b.Protokol -eq 'http' -and $b.Port -eq '80') -or ($b.Protokol -eq 'https' -and $b.Port -eq '443')) { $b.Ad } else { "$($b.Ad):$($b.Port)" }
    if ($adresler -notcontains $a) { $adresler += $a }
}
if ($adresler.Count -eq 0) { Dur "Sitenin baglamasinda Host name (alan adi) yok. IIS Manager > site > Bindings > Edit > Host name: or. faceid.example.com yazin." }
if (-not $https) { Write-Output 'UYARI: sitede https baglamasi yok. Sifreler ve oturum agda acik gider; https baglamasi + sertifika onerilir.' }

# ------------------------------------------------------------------ 4) Python ortami (.venv) ve paketler
Adim 'Python ortami (.venv) ve paketler'
$vpy = Join-Path $kok '.venv\Scripts\python.exe'
$cfg = Join-Path $kok '.venv\pyvenv.cfg'
$home_ = $null
if (Test-Path $cfg) { $m = Select-String -LiteralPath $cfg -Pattern '^\s*home\s*=\s*(.+)$' | Select-Object -First 1; if ($m) { $home_ = $m.Matches[0].Groups[1].Value.Trim() } }
if ((Test-Path $vpy) -and (-not $home_ -or -not (Test-Path (Join-Path $home_ 'python.exe')))) {
    Write-Output '.venv baska bir bilgisayardan kopyalanmis; yeniden olusturuluyor'
    Remove-Item -LiteralPath (Join-Path $kok '.venv') -Recurse -Force
}
if (-not (Test-Path $vpy)) {
    $py = $null
    foreach ($aday in @('py -3.11', 'py -3', 'python')) {
        try { $v = & cmd /c "$aday --version 2>&1"; if ($v -match 'Python 3\.(\d+)' -and [int]$Matches[1] -ge 10) { $py = $aday; Write-Output "$aday -> $v"; break } } catch {}
    }
    if (-not $py) { Dur 'Python 3.10+ bulunamadi. python.org/downloads adresinden Python 3.11 kurun ("Install for all users" secili) ve tekrar calistirin.' }
    & cmd /c "$py -m venv `"$kok\.venv`""
    if ($LASTEXITCODE) { Dur '.venv olusturulamadi' }
    $m = Select-String -LiteralPath $cfg -Pattern '^\s*home\s*=\s*(.+)$' | Select-Object -First 1
    $home_ = $m.Matches[0].Groups[1].Value.Trim()
}
& $vpy -m pip install --disable-pip-version-check -q --use-feature=truststore -r requirements.txt
if ($LASTEXITCODE) { Dur 'paketler kurulamadi (internet / vekil sunucu ayarlarini kontrol edin)' }
Write-Output "Python: $home_  (paketler tamam)"
& $vpy -X utf8 modelleri_indir.py
if ($LASTEXITCODE) { Dur 'modeller indirilemedi (yukaridaki HATA satirina bakin)' }

# ------------------------------------------------------------------ 5) .env ve alan adi
Adim '.env ayar dosyasi'
$envYol = Join-Path $kok '.env'
if (-not (Test-Path $envYol)) {
    Copy-Item (Join-Path $kok '.env.ornek') $envYol
    Dur ".env olusturuldu (.env.ornek kopyasi). Simdi $envYol dosyasini doldurun (kamera adresi, kapi) ve bu betigi tekrar calistirin."
}
$utf8 = New-Object System.Text.UTF8Encoding($false)
$metin = [IO.File]::ReadAllText($envYol, $utf8)
$satir = 'FACEID_ADRES=' + ($adresler -join ',')
if ($metin -match '(?m)^[ \t]*FACEID_ADRES[ \t]*=.*$') { $metin = [regex]::Replace($metin, '(?m)^[ \t]*FACEID_ADRES[ \t]*=.*$', $satir) }
else { $metin = $metin.TrimEnd("`r", "`n") + "`r`n$satir`r`n" }
[IO.File]::WriteAllText($envYol, $metin, $utf8)
Write-Output "$satir  (.env'e yazildi)"
$env:PYTHONIOENCODING = 'utf-8'
& $vpy -X utf8 kontrol.py --ag
if ($LASTEXITCODE) { Dur 'ayar/ag dogrulamasi basarisiz (yukaridaki SORUNLAR listesi; .env duzeltip tekrar calistirin)' }

# ------------------------------------------------------------------ 6) eski baslatma yontemleri
Adim 'Eski baslatma yontemleri (IIS ile ayni anda calismamali)'
$gorev = Get-ScheduledTask -TaskName 'FaceID Bekci' -ErrorAction SilentlyContinue
if ($gorev -and (($gorev.Actions | ForEach-Object { "$($_.Arguments) $($_.WorkingDirectory)" }) -join ' ') -like "*$kok*") {
    Disable-ScheduledTask -TaskName 'FaceID Bekci' | Out-Null
    Write-Output "'FaceID Bekci' gorevi kapatildi (artik IIS baslatiyor ve cokunce yeniden baslatiyor)"
} else { Write-Output 'bu klasore ait Bekci gorevi yok' }
$pidDosya = Join-Path $kok 'data\log\galeri.pid'
if (Test-Path $pidDosya) {
    $eski = (Get-Content $pidDosya -ErrorAction SilentlyContinue | Select-Object -First 1)
    $islem = if ($eski) { Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$eski)" -ErrorAction SilentlyContinue }
    if ($islem -and $islem.CommandLine -match 'galeri\.py') {
        Get-CimInstance Win32_Process -Filter "ParentProcessId=$([int]$eski)" | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Stop-Process -Id ([int]$eski) -Force -ErrorAction SilentlyContinue
        Write-Output "baslat.ps1 ile acilmis FaceID durduruldu (islem $eski)"
    }
    Remove-Item $pidDosya -Force -ErrorAction SilentlyContinue
}

# ------------------------------------------------------------------ 7) uygulama havuzu
Adim "Uygulama havuzu: $havuz"
$baskasi = @($sm.Sites | Where-Object { $_.Name -ne $siteAd -and @($_.Applications | Where-Object { $_.ApplicationPoolName -eq $havuz }).Count })
if ($baskasi.Count -gt 0 -or -not $sm.ApplicationPools[$havuz]) {
    $yeni = "$siteAd FaceID"
    Write-Output "havuz baska sitelerle ortak ya da yok; FaceID'ye ozel havuz: $yeni"
    if (-not $sm.ApplicationPools[$yeni]) { $sm.ApplicationPools.Add($yeni) | Out-Null }
    $sm.Sites[$siteAd].Applications['/'].ApplicationPoolName = $yeni
    $havuz = $yeni
}
# Python uygulamasi: .NET yok; bosta kapanmaz (kamera ve kapi surekli calismali); zamanli geri donusum yok;
# eski ve yeni surec ust uste binmez (iki kopya ayni kapiyi iki kez acmasin)
$ap = $sm.ApplicationPools[$havuz]
$ap.ManagedRuntimeVersion = ''
$ap.StartMode = 'AlwaysRunning'
$ap.Enable32BitAppOnWin64 = $false
$ap.ProcessModel.IdleTimeout = [TimeSpan]::Zero
$ap.Recycling.PeriodicRestart.Time = [TimeSpan]::Zero
$ap.Recycling.PeriodicRestart.Schedule.Clear()
$ap.Recycling.DisallowOverlappingRotation = $true
$sm.Sites[$siteAd].Applications['/'].SetAttributeValue('preloadEnabled', $true)
$sm.Sites[$siteAd].ServerAutoStart = $true
$sm.CommitChanges()
# web.config'teki bolumler bu sitede kullanilabilsin (IIS 'handlers' bolumunu varsayilan olarak sitelere kapatir -> 500.19)
foreach ($bolum in 'system.webServer/handlers', 'system.webServer/httpPlatform', 'system.webServer/applicationInitialization',
                   'system.webServer/security/requestFiltering', 'system.webServer/httpErrors', 'system.webServer/urlCompression',
                   'system.webServer/httpProtocol') {
    $c = cmd /c "`"$appcmd`" unlock config `"$siteAd/`" -section:$bolum -commit:apphost 2>&1"
    if ($LASTEXITCODE -and "$c" -notmatch 'already unlocked|zaten') { Write-Output "UYARI: $bolum acilamadi: $c" }
}
$c = cmd /c "`"$appcmd`" list config `"$siteAd/`" -section:system.webServer/handlers 2>&1"
if ($LASTEXITCODE) { Dur "web.config bolumleri acilamadi: $c" }
Write-Output 'web.config bolumleri bu site icin acik'
$kimlik = switch ($ap.ProcessModel.IdentityType.ToString()) {
    'LocalSystem' { 'NT AUTHORITY\SYSTEM' } 'LocalService' { 'NT AUTHORITY\LOCAL SERVICE' }
    'NetworkService' { 'NT AUTHORITY\NETWORK SERVICE' } 'SpecificUser' { $ap.ProcessModel.UserName }
    default { "IIS AppPool\$havuz" }
}
Write-Output "havuz ayarlandi (hep acik, bosta kapanmaz, geri donusum yok, ust uste binmez); kimlik: $kimlik"

# ------------------------------------------------------------------ 8) klasor izinleri
Adim 'Klasor izinleri'
foreach ($d in 'data', 'guvenlik') { New-Item -ItemType Directory -Force (Join-Path $kok $d) | Out-Null }
function Izin($yol, $hak) { & icacls "$yol" /grant "${kimlik}:(OI)(CI)$hak" /T /C /Q | Out-Null; if ($LASTEXITCODE) { Write-Output "UYARI: izin verilemedi: $yol" } }
Izin $kok 'RX'                                 # kod, modeller, .env okunur
Izin (Join-Path $kok 'data') 'M'               # kayitlar, fotograflar, gunlukler yazilir
Izin (Join-Path $kok 'guvenlik') 'M'           # yonetici hesaplari
Izin $home_ 'RX'                               # Python'un kendisi (.venv bunu kullanir)
Write-Output "$kimlik : klasor okuma, data ve guvenlik yazma, Python okuma"

# ------------------------------------------------------------------ 9) baslat ve dogrula
Adim 'Baslatma ve saglik kontrolu'
@{ site = $siteAd; havuz = $havuz; adres = $adresler; https = $https; tarih = (Get-Date -Format s) } | ConvertTo-Json |
    Set-Content -Encoding ascii (Join-Path $kok 'data\iis.json')
$sm = New-Object Microsoft.Web.Administration.ServerManager
$ap = $sm.ApplicationPools[$havuz]
if ($ap.State -eq 'Started') { $ap.Recycle() | Out-Null } else { $ap.Start() | Out-Null }
if ($sm.Sites[$siteAd].State -ne 'Started') {
    try { $sm.Sites[$siteAd].Start() | Out-Null }
    catch { Dur ("Site baslatilamadi: {0}. Genelde sitenin portunu baska bir program kullaniyordur (netstat -ano ile bakin) ya da ayni port+alan adini baska bir IIS sitesi kullaniyordur." -f $_.Exception.Message) }
}
$bag = $baglar | Sort-Object { $_.Protokol -ne 'http' } | Select-Object -First 1
$ip = if ($bag.Ip -in '*', '') { '127.0.0.1' } else { $bag.Ip }
$url = "$($bag.Protokol)://${ip}:$($bag.Port)/api/saglik"
$hostBaslik = if (($bag.Protokol -eq 'http' -and $bag.Port -eq '80') -or ($bag.Protokol -eq 'https' -and $bag.Port -eq '443')) { $bag.Ad } else { "$($bag.Ad):$($bag.Port)" }
if ($bag.Protokol -eq 'https') {
    if (-not ('FaceIDKurulumSertifika' -as [type])) {
        Add-Type 'using System.Net; using System.Security.Cryptography.X509Certificates; public class FaceIDKurulumSertifika : ICertificatePolicy { public bool CheckValidationResult(ServicePoint s, X509Certificate c, WebRequest r, int p) { return r.RequestUri.Host == "127.0.0.1"; } }'
    }
    [Net.ServicePointManager]::CertificatePolicy = New-Object FaceIDKurulumSertifika
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
}
Write-Output "bekleniyor: $url (Host: $hostBaslik) - modeller yuklenirken 1-2 dakika surebilir"
$tamam = $false
for ($i = 0; $i -lt 60 -and -not $tamam; $i++) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing $url -Headers @{ Host = $hostBaslik } -TimeoutSec 10
        if ($r.StatusCode -eq 200) { $tamam = $true }
    } catch { Start-Sleep 3 }
}
if (-not $tamam) { Dur "FaceID IIS altinda cevap vermedi. Hata ayrintisi: $kok\data\log\iis_*.log ve galeri_hata kayitlari; IIS Manager > site > Browse ile deneyin." }
Write-Output 'FaceID IIS altinda calisiyor'

$ilk = $adresler[0]
Write-Output "`nKURULUM BITTI. Adres: $(if ($https) { 'https' } else { 'http' })://$ilk/"
if (-not (Test-Path (Join-Path $kok 'guvenlik\yoneticiler.json'))) {
    Write-Output "ILK YONETICI (bu sunucuda, bir kez): $vpy yonetici.py ekle <ad>   (sifre ilk giriste degistirilir)"
}
Write-Output 'Kapi modu ilk acilista DENEME''dir; kapiyla deneme yapmadan Aktif''e gecmeyin.'
Write-Output 'Yeniden baslatmak icin: IIS Manager > Application Pools > havuz > Recycle (baslat.ps1 KULLANMAYIN).'
} catch {
    Write-Output "`nHATA: $($_.Exception.Message)"
    Write-Output $_.ScriptStackTrace
    Stop-Transcript | Out-Null
    exit 1
}
Stop-Transcript | Out-Null
