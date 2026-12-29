# FaceID'yi IIS altinda calisacak sekilde TEK SEFERLIK hazirlar (KURULUM.cmd bunu calistirir). Ayrinti: IIS_KURULUM.md
#
#   1) Klasoru sunucuya kopyalayin (or. C:\inetpub\FaceID).
#   2) IIS Manager > Sites > Add Website: Site name = faceid.example.com, Physical path = bu klasor,
#      Binding: https / 443, Host name = faceid.example.com, SSL certificate = sirket sertifikasi.
#   3) KURULUM.cmd dosyasina cift tiklayin (2. adimdan once de calistirilabilir: site olusana kadar bekler).
#
# Yaptiklari: IIS ozellikleri + HttpPlatformHandler, Media Foundation (goruntu kitapligi icin), Python denemesi, uygulama
# havuzu (hep acik, bosta kapanmaz, geri donusum yok, ust uste binmez), klasor izinleri, saglik kontrolu.
# Internet gerekmez. Tekrar calistirmak zararsizdir (ayarlari yeniden uygular).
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
$varsayilanAd = 'faceid.example.com'
$sunucu = (Get-CimInstance Win32_OperatingSystem).ProductType -ne 1

try {
# ------------------------------------------------------------------ 1) IIS ozellikleri
Adim 'IIS ozellikleri'
$gerekli = (Test-Path $appcmd) -and (Test-Path (Join-Path $inetsrv 'warmup.dll'))
if ($gerekli) {
    Write-Output 'IIS ve Application Initialization kurulu'
} else {
    if ($sunucu) {
        Install-WindowsFeature Web-Server, Web-Http-Errors, Web-Http-Logging, Web-Filtering, Web-AppInit, Web-Mgmt-Console | Out-Null
    } else {
        Enable-WindowsOptionalFeature -Online -All -NoRestart -FeatureName IIS-WebServerRole, IIS-WebServer, IIS-CommonHttpFeatures, `
            IIS-HttpErrors, IIS-RequestFiltering, IIS-HttpLogging, IIS-ApplicationInit, IIS-ManagementConsole | Out-Null
    }
    Write-Output 'IIS ozellikleri kuruldu'
}

# ------------------------------------------------------------------ 1b) Python ve goruntu kitapliklari (klasorun icinde)
Adim 'Python (klasorun icinde) ve goruntu kitapliklari'
$vpy = Join-Path $kok 'python\python.exe'
if (-not (Test-Path $vpy)) { Dur "$vpy yok. Klasor eksik kopyalanmis: FaceID_IIS klasorunun TAMAMINI kopyalayin (paketle.ps1 hazirlar)." }
foreach ($m in 'auraface_glintr100.onnx', 'face_detection_yunet_2023mar.onnx', 'object_detection_yolox_2022nov.onnx') {
    if (-not (Test-Path (Join-Path $kok "models\$m"))) { Dur "models\$m yok. Klasor eksik kopyalanmis." }
}
if ($sunucu -and -not (Test-Path (Join-Path $env:windir 'System32\MFPlat.dll'))) {
    Write-Output 'Windows Media Foundation kuruluyor (OpenCV bunsuz acilmaz) ...'
    $mf = Install-WindowsFeature Server-Media-Foundation
    if (-not $mf.Success) { Dur 'Media Foundation kurulamadi. Server Manager > Add Roles and Features > Features > Media Foundation secip kurun, sonra tekrar calistirin.' }
    if ("$($mf.RestartNeeded)" -eq 'Yes') { Dur 'Media Foundation kuruldu ama sunucunun yeniden baslatilmasi gerekiyor. Sunucuyu uygun bir zamanda yeniden baslatip KURULUM.cmd dosyasini tekrar calistirin.' }
}
$v = cmd /c "`"$vpy`" -s -c `"import sys,cv2,numpy,onnxruntime;print('Python',sys.version.split()[0],'OpenCV',cv2.__version__,'onnxruntime',onnxruntime.__version__)`" 2>&1"
if ($LASTEXITCODE) { Dur "Python ya da goruntu kitapligi acilamadi: $($v -join ' ')" }
Write-Output "$v"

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
function SiteleriBul($sm) {
    @($sm.Sites | Where-Object {
        $a = $_.Applications['/']
        if ($Site) { $_.Name -eq $Site } else { $a -and ([Environment]::ExpandEnvironmentVariables($a.VirtualDirectories['/'].PhysicalPath).TrimEnd('\') -ieq $kok) }
    })
}
$sm = New-Object Microsoft.Web.Administration.ServerManager
$siteler = @(SiteleriBul $sm)
if ($siteler.Count -eq 0) {
    Write-Output "Bu klasoru kullanan site henuz yok. SIMDI IIS Manager'da olusturun; bu pencere acik kalsin, kendisi devam eder:"
    Write-Output "  Sites > Add Website"
    Write-Output "  Site name     : $varsayilanAd"
    Write-Output "  Physical path : $kok"
    Write-Output "  Binding       : https, 443, Host name: $varsayilanAd, SSL certificate: sirket sertifikasi"
    $son = (Get-Date).AddMinutes(60)
    while ($siteler.Count -eq 0 -and (Get-Date) -lt $son) {
        Start-Sleep 5
        $sm = New-Object Microsoft.Web.Administration.ServerManager
        $siteler = @(SiteleriBul $sm)
    }
    if ($siteler.Count -eq 0) { Dur "Bir saat icinde site olusturulmadi. Siteyi olusturup KURULUM.cmd dosyasini tekrar calistirin." }
    Start-Sleep 3
    $sm = New-Object Microsoft.Web.Administration.ServerManager
    $siteler = @(SiteleriBul $sm)
}
if ($siteler.Count -gt 1) { Dur ("Bu klasoru kullanan birden cok site var: {0}. Hangisi oldugunu -Site <ad> ile verin." -f (($siteler | ForEach-Object Name) -join ', ')) }
$siteAd = $siteler[0].Name
$havuz = $siteler[0].Applications['/'].ApplicationPoolName
Write-Output "site: $siteAd  uygulama havuzu: $havuz"
# https baglamasi yoksa ve sunucuda bu ada uygun sertifika varsa baglama eklenir (https olmadan giris reddedilir)
function SertifikaBul($ad) {
    $joker = '*.' + ($ad -split '\.', 2)[1]
    Get-ChildItem Cert:\LocalMachine\My | Where-Object {
        $_.HasPrivateKey -and $_.NotBefore -le (Get-Date) -and $_.NotAfter -gt (Get-Date) -and
        (@($_.DnsNameList | ForEach-Object { $_.Unicode }) | Where-Object { $_ -ieq $ad -or $_ -ieq $joker })
    } | Sort-Object NotAfter -Descending | Select-Object -First 1
}
$siteNesne = $sm.Sites[$siteAd]
$ilkAd = @($siteNesne.Bindings | Where-Object { $_.Protocol -in 'http', 'https' -and $_.Host } | ForEach-Object { $_.Host.ToLower() }) | Select-Object -First 1
if (-not $ilkAd) { $ilkAd = $varsayilanAd }
if (-not @($siteNesne.Bindings | Where-Object { $_.Protocol -eq 'https' }).Count) {
    $sert = SertifikaBul $ilkAd
    if ($sert) {
        $siteNesne.Bindings.Add("*:443:$ilkAd", $sert.GetCertHash(), 'My', [Microsoft.Web.Administration.SslFlags]::Sni) | Out-Null
        $sm.CommitChanges()
        $sm = New-Object Microsoft.Web.Administration.ServerManager
        $siteler = @(SiteleriBul $sm)
        Write-Output "https baglamasi eklendi: $ilkAd (sertifika: $($sert.Subject), bitis $($sert.NotAfter.ToString('yyyy-MM-dd')))"
    }
}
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
if ($adresler.Count -eq 0) {
    $adresler = @($varsayilanAd)
    Write-Output "  Host name bos; adres olarak $varsayilanAd kullanilacak"
}

# ------------------------------------------------------------------ 4) alan adi
Adim 'Alan adi'
if (@($adresler | Where-Object { $_ -ne $varsayilanAd }).Count) {      # web.config'teki addan farkli: .env'ye yazilir
    $envYol = Join-Path $kok '.env'
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    $metin = if (Test-Path $envYol) { [IO.File]::ReadAllText($envYol, $utf8) } else { '' }
    $satir = 'FACEID_ADRES=' + ($adresler -join ',')
    if ($metin -match '(?m)^[ \t]*FACEID_ADRES[ \t]*=') { $metin = [regex]::Replace($metin, '(?m)^[ \t]*FACEID_ADRES[ \t]*=[^\r\n]*', $satir) }
    else { $metin = ($metin.TrimEnd("`r", "`n") + "`r`n$satir`r`n").TrimStart("`r", "`n") }
    [IO.File]::WriteAllText($envYol, $metin, $utf8)
}
Write-Output ($adresler -join ', ')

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
$ap.ProcessModel.LoadUserProfile = $true            # cihaz sifreleri bu hesabin Windows korumasiyla (DPAPI) saklanir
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
# 'Server: Microsoft-IIS' basligi gizlensin (eski surumlerde bu ayar yok; olmazsa onemli degil)
cmd /c "`"$appcmd`" set config `"$siteAd/`" -section:system.webServer/security/requestFiltering /removeServerHeader:true /commit:apphost >nul 2>&1" | Out-Null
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
Write-Output "$kimlik : klasor okuma, data ve guvenlik yazma"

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
if (-not ('FaceIDSaglik' -as [type])) { Add-Type -TypeDefinition @'
using System; using System.IO; using System.Net.Security; using System.Net.Sockets; using System.Security.Authentication; using System.Text;
public static class FaceIDSaglik {   // sitenin kendisine, alan adiyla sorar (DNS kaydi henuz yoksa da calisir); sertifika burada denetlenmez
    public static string Sor(string ip, int port, bool https, string ad, string baslik) {
        using (var c = new TcpClient()) {
            c.Connect(ip, port); c.ReceiveTimeout = 60000; c.SendTimeout = 10000; Stream s = c.GetStream();
            if (https) { var t = new SslStream(s, false, (a, b, d, e) => true); t.AuthenticateAsClient(ad, null, SslProtocols.Tls12, false); s = t; }
            var q = Encoding.ASCII.GetBytes("GET /api/saglik HTTP/1.1\r\nHost: " + baslik + "\r\nConnection: close\r\n\r\n"); s.Write(q, 0, q.Length); s.Flush();
            return new StreamReader(s, Encoding.UTF8).ReadLine() ?? "";
        }
    }
}
'@ }
$bag = $baglar | Sort-Object { $_.Protokol -ne 'https' } | Select-Object -First 1
$ip = if ($bag.Ip -in '*', '') { '127.0.0.1' } else { $bag.Ip }
$ad = if ($bag.Ad) { $bag.Ad } else { ($adresler[0] -split ':')[0] }
$hostBaslik = if (($bag.Protokol -eq 'http' -and $bag.Port -eq '80') -or ($bag.Protokol -eq 'https' -and $bag.Port -eq '443')) { $ad } else { "${ad}:$($bag.Port)" }
Write-Output "bekleniyor: $($bag.Protokol)://$hostBaslik/ - modeller yuklenirken 1-2 dakika surebilir"
$tamam = $false; $sonYanit = ''
$bitis = (Get-Date).AddMinutes(4)
while (-not $tamam -and (Get-Date) -lt $bitis) {
    try { $sonYanit = [FaceIDSaglik]::Sor($ip, [int]$bag.Port, $bag.Protokol -eq 'https', $ad, $hostBaslik) } catch { $sonYanit = $_.Exception.GetBaseException().Message }
    if ($sonYanit -match '^HTTP/1\.[01] 200') { $tamam = $true } else { Start-Sleep 3 }
}
if (-not $tamam) { Dur "FaceID IIS altinda cevap vermedi (son yanit: $sonYanit). Hata ayrintisi: $kok\data\log\iis_*.log ve galeri_hata kayitlari; IIS Manager > site > Browse ile deneyin." }
Write-Output 'FaceID IIS altinda calisiyor'

$ilk = $adresler[0]
Write-Output "`nKURULUM BITTI. Adres: $(if ($https) { 'https' } else { 'http' })://$ilk/"
if (-not $https) {
    Write-Output "`n*** GIRIS YAPILAMAZ: sitede https yok ve sunucuda $ilkAd icin uygun sertifika bulunamadi."
    Write-Output '*** IIS Manager > site > Bindings > Add > https, 443, Host name + SSL certificate ekleyin, sonra KURULUM.cmd dosyasini tekrar calistirin.'
}
try { [Net.Dns]::GetHostEntry(($ilk -split ':')[0]) | Out-Null } catch { Write-Output "`nNOT: $ilk DNS'te bulunamadi. Bilgi islem bu ada sunucunun IP adresini tanimlamali." }
if (-not (Test-Path (Join-Path $kok 'guvenlik\yoneticiler.json'))) {
    Write-Output "`nILK YONETICI (bu sunucuda, bir kez): $vpy yonetici.py ekle <ad>"
}
Write-Output "`nSIRADAKI: 1) Eski bilgisayardaki FaceID'yi kapatin (ikisi birlikte calisirsa kapi iki kez acilir)."
Write-Output '          2) Giris yapip Cihazlar sayfasindan kamera, kapi ve (varsa) Luxriot bilgilerini bir kez yazin (sifreler guvenlik geregi tasinmaz).'
Write-Output "          3) Kapi modu DENEME'dir; goruntuyu gorup deneme yaptiktan sonra Aktif'e gecin."
Write-Output 'Yeniden baslatmak icin: IIS Manager > Application Pools > havuz > Recycle (baslat.ps1 KULLANMAYIN).'
} catch {
    Write-Output "`nHATA: $($_.Exception.Message)"
    Write-Output $_.ScriptStackTrace
    Stop-Transcript | Out-Null
    exit 1
}
Stop-Transcript | Out-Null
