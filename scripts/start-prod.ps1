@'
param(
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8000,
    [string]$JwtSecret = $env:JWT_SECRET,
    [string]$WebhookSecret = $env:WEBHOOK_SIGNING_SECRET,
    [int]$WebhookMaxAgeSeconds = 300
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

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $pythonExe
$psi.Arguments = "-m uvicorn app.api.main:app --host $BindHost --port $Port"
$psi.WorkingDirectory = $repoRoot
$psi.UseShellExecute = $false

foreach ($kv in $envMap.GetEnumerator()) {
    $psi.EnvironmentVariables[$kv.Key] = $kv.Value
}

Write-Host "Demarrage PROD Uvicorn sur http://${BindHost}:${Port} (environnement isole)..."
$proc = [System.Diagnostics.Process]::Start($psi)
Start-Sleep -Seconds 2

if ($proc.HasExited) {
    throw "Uvicorn s'est arrete immediatement (code: $($proc.ExitCode))."
}

Write-Host "API PROD demarree (PID: $($proc.Id)). Arret : Stop-Process -Id $($proc.Id)"
'@ | Set-Content -Path "scripts\start-prod.ps1" -Encoding UTF8
