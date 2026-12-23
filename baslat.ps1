# FaceID yonetim ekranini ve canli kamerayi arka planda baslatir (sadece bu bilgisayar: http://127.0.0.1:<FACEID_PORT>/)
#   powershell -ExecutionPolicy Bypass -File baslat.ps1
# Python: projenin kendi ortami (.venv, kurulum.ps1 olusturur), yoksa sistemdeki "py".
Set-Location $PSScriptRoot
if (Test-Path data\iis.json) {             # IIS altinda calisiyor: burada baslatmak ikinci kopya olur
    Write-Output 'FaceID bu sunucuda IIS altinda calisiyor. Yeniden baslatmak icin: IIS Manager > Application Pools > FaceID havuzu > Recycle.'
    exit 1
}
New-Item -ItemType Directory -Force data\log | Out-Null
$port = '8770'
if (Test-Path .env) { $s = Select-String -LiteralPath .env -Pattern '^\s*FACEID_PORT\s*=\s*(\d+)' | Select-Object -First 1; if ($s) { $port = $s.Matches[0].Groups[1].Value } }
$pidDosya = "data\log\galeri.pid"
if (Test-Path $pidDosya) {
    $eski = Get-Content $pidDosya -ErrorAction SilentlyContinue
    if ($eski -and (Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$eski)" | Where-Object { $_.CommandLine -match 'galeri\.py' })) { try { Stop-Process -Id ([int]$eski) -Force -ErrorAction Stop } catch {} }
}
# yalniz BU klasordeki galeri.py (baska klasordeki FaceID kopyasina dokunulmaz)
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*$PSScriptRoot\galeri.py*" } |
    ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }
Start-Sleep 2
$venv = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (Test-Path $venv) { $exe = $venv; $arg = '"' + (Join-Path $PSScriptRoot 'galeri.py') + '"' } else { $exe = 'py'; $arg = '"' + (Join-Path $PSScriptRoot 'galeri.py') + '"' }
$p = Start-Process -FilePath $exe -ArgumentList $arg -WorkingDirectory $PSScriptRoot -WindowStyle Hidden `
     -RedirectStandardOutput data\log\galeri.log -RedirectStandardError data\log\galeri_hata.log -PassThru
$p.Id | Out-File -Encoding ascii $pidDosya
# gercekten acildi mi: sunucu yanit verene ya da islem kapanana kadar bekle (https'te yalniz islem denetlenir)
$https = (Test-Path .env) -and (Select-String -LiteralPath .env -Pattern '^\s*FACEID_TLS_SERTIFIKA\s*=\s*\S' -Quiet)
$son = (Get-Date).AddSeconds(60)
$acildi = $false
while (-not $acildi -and -not $p.HasExited -and (Get-Date) -lt $son) {
    Start-Sleep -Milliseconds 500
    if ($https) { Start-Sleep 5; $acildi = -not $p.HasExited; continue }
    try { $acildi = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "http://127.0.0.1:$port/api/saglik").StatusCode -eq 200 -and -not $p.HasExited } catch {}
}
if (-not $acildi) {
    Write-Output "FaceID ACILAMADI. Ayrinti: $PSScriptRoot\data\log\galeri_hata.log"
    Get-Content data\log\galeri_hata.log, data\log\galeri.log -Tail 5 -ErrorAction SilentlyContinue
    exit 1
}
Write-Output "FaceID calisiyor: $(if ($https) { 'https' } else { 'http' })://127.0.0.1:$port/  (islem $($p.Id))"
