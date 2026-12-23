# FaceID bekçisi: Görev Zamanlayıcı her dakika (ve oturum açılınca) çalıştırır.
# Sunucu yanıt veriyorsa hiçbir şey yapmaz. Yanıt yoksa (çökmüş / hiç başlamamış) baslat.ps1 ile yeniden başlatır.
# Çöken sürümün hata günlüğü silinmesin diye önce data\log\cokme_<zaman>.log olarak saklanır.
Set-Location $PSScriptRoot
if (Test-Path data\iis.json) { exit 0 }   # IIS altinda: IIS baslatir ve cokunce kendisi yeniden baslatir (iis_kurulum.ps1)
New-Item -ItemType Directory -Force data\log | Out-Null
$gunluk = 'data\log\izle.log'
function Yaz($m) { Add-Content -LiteralPath $gunluk -Value ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) -Encoding UTF8 }

$port = '8770'
if (Test-Path .env) { $s = Select-String -LiteralPath .env -Pattern '^\s*FACEID_PORT\s*=\s*(\d+)' | Select-Object -First 1; if ($s) { $port = $s.Matches[0].Groups[1].Value } }
$sema = 'http'
if (Test-Path .env) { if (Select-String -LiteralPath .env -Pattern '^\s*FACEID_TLS_SERTIFIKA\s*=\s*\S' -Quiet) { $sema = 'https' } }
if ($sema -eq 'https') {   # saglik kontrolu sadece 127.0.0.1'e: sertifika adi 127.0.0.1 icin olmayabilir, yalniz o adres icin kabul
    if (-not ('FaceIDYerelSertifika' -as [type])) { Add-Type -TypeDefinition @'
using System.Net; using System.Security.Cryptography.X509Certificates;
public class FaceIDYerelSertifika : ICertificatePolicy {
    public bool CheckValidationResult(ServicePoint s, X509Certificate c, WebRequest r, int p) { return r.RequestUri.Host == "127.0.0.1"; }
}
'@ }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    [Net.ServicePointManager]::CertificatePolicy = New-Object FaceIDYerelSertifika
}
try {
    $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 8 "${sema}://127.0.0.1:$port/api/saglik"
    if ($r.StatusCode -eq 200) { exit 0 }                       # çalışıyor
} catch {}

# Yanıt yok. Yeni başlamış bir işlem olabilir: 90 sn'den gençse bekle (bir sonraki kontrolde bakılır).
$calisan = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*$PSScriptRoot\galeri.py*" }
foreach ($c in $calisan) {
    if (((Get-Date) - $c.CreationDate).TotalSeconds -lt 90) { exit 0 }
}

$hata = 'data\log\galeri_hata.log'
if ((Test-Path $hata) -and (Get-Item $hata).Length -gt 0) {
    Copy-Item $hata ("data\log\cokme_{0}.log" -f (Get-Date -Format 'yyyyMMdd_HHmmss'))
}
Yaz ("sunucu yanit vermiyor (calisan islem: {0}) -> yeniden baslatiliyor" -f @($calisan).Count)
$cikti = & (Join-Path $PSScriptRoot 'baslat.ps1') 2>&1
Yaz ($cikti -join ' ')
