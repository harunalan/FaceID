# FaceID'yi elle acar (FaceID kisayolu bunu calistirir):
#  1) sunucu calismiyorsa baslatir (baslat.ps1) ve hazir olmasini bekler
#  2) tarayicida arayuzu acar: http://127.0.0.1:<FACEID_PORT>/ (yonetici girisi istenir; ana anahtar arayuzden acilir)
Set-Location $PSScriptRoot
if (Test-Path data\iis.json) {             # IIS altinda: sitenin adresini ac
    $i = Get-Content data\iis.json -Raw | ConvertFrom-Json
    Start-Process ("{0}://{1}/#canli" -f $(if ($i.https) { 'https' } else { 'http' }), @($i.adres)[0])
    exit 0
}
New-Item -ItemType Directory -Force data\log | Out-Null
function Yaz($m) { Add-Content -LiteralPath 'data\log\izle.log' -Value ("{0} [kisayol] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) -Encoding UTF8 }
function Uyari($m) {
    Add-Type -AssemblyName System.Windows.Forms
    [void][System.Windows.Forms.MessageBox]::Show($m, 'FaceID', 'OK', 'Warning')
}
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
$url = "${sema}://127.0.0.1:$port"
function Durum { try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "$url/api/saglik").Content | ConvertFrom-Json } catch { $null } }

$d = Durum
if (-not $d) {
    Yaz 'sunucu calismiyor -> baslatiliyor'
    & (Join-Path $PSScriptRoot 'baslat.ps1') | Out-Null
    $son = (Get-Date).AddSeconds(90)
    while (-not $d -and (Get-Date) -lt $son) { Start-Sleep 2; $d = Durum }
    if (-not $d) {
        Yaz 'sunucu 90 sn icinde acilmadi'
        Uyari "FaceID baslatilamadi.`n`nAyrintilar: $PSScriptRoot\data\log\galeri_hata.log"
        exit 1
    }
}
Start-Process "$url/#canli"
