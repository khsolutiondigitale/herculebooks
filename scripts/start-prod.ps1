param(
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8000,
    [string]$JwtSecret = $env:JWT_SECRET,
    [string]$WebhookSecret = $env:WEBHOOK_SIGNING_SECRET,
    [int]$WebhookMaxAgeSeconds = 300,
    [switch]$Foreground
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not $env:DATABASE_URL) {
    throw "DATABASE_URL manquant dans l'environnement."
}
if (-not $JwtSecret -or $JwtSecret.Length -lt 32) {
    throw "JWT_SECRET requis (32 caracteres minimum) pour demarrer en PROD."
}
if (-not $WebhookSecret) {
    throw "WEBHOOK_SIGNING_SECRET requis pour demarrer en PROD."
}

$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    $pids = ($busy | Select-Object -ExpandProperty OwningProcess -Unique) -join ", "
    throw "Le port $Port est deja utilise (PID: $pids)."
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonExe = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $pythonExe)) {
    $pythonExe = "python"
}

$envMap = @{
    APP_ENV                 = "prod"
    JWT_SECRET              = $JwtSecret
    WEBHOOK_SIGNING_SECRET  = $WebhookSecret
    WEBHOOK_MAX_AGE_SECONDS = [string]$WebhookMaxAgeSeconds
}

if ($Foreground) {
    foreach ($kv in $envMap.GetEnumerator()) {
        Set-Item -Path "Env:$($kv.Key)" -Value $kv.Value
    }
    Set-Location $repoRoot
    & $pythonExe -m uvicorn app.api.main:app --host $BindHost --port $Port
    exit $LASTEXITCODE
}

$logDir = Join-Path $repoRoot "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$outLog = Join-Path $logDir "uvicorn-prod-$Port.out.log"
$errLog = Join-Path $logDir "uvicorn-prod-$Port.err.log"

$envPrefix = ($envMap.GetEnumerator() | ForEach-Object { "`$env:$($_.Key)='$($_.Value.Replace("'","''"))'" }) -join "; "
$cmd = "Set-Location '$repoRoot'; $envPrefix; & '$pythonExe' -m uvicorn app.api.main:app --host $BindHost --port $Port 1>> '$outLog' 2>> '$errLog'"

$proc = Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $cmd) -PassThru -WindowStyle Hidden

$ready = $false
for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Milliseconds 500
    $listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($listening) {
        $ready = $true
        break
    }
}

if (-not $ready) {
    Write-Host "Echec du demarrage PROD sur ${BindHost}:${Port}. Dernieres erreurs :"
    if (Test-Path $errLog) { Get-Content $errLog -Tail 25 }
    throw "Uvicorn n'ecoute pas sur le port $Port."
}

Write-Host "API PROD demarree (PID: $($proc.Id), logs: $outLog / $errLog). Arret : Stop-Process -Id $($proc.Id)"
