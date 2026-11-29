<#
.SYNOPSIS
Launch a free public TrustChain V2 preview via Cloudflare Quick Tunnel (trycloudflare.com).

.DESCRIPTION
Starts the local FastAPI backend (keeping data/private/ strictly on this machine) and opens
an HTTPS + WSS Cloudflare Quick Tunnel using cloudflared (no paid plan or domain required).
- By default (-ServeFrontend), serves the built frontend/dist directly through FastAPI on
  the single tunnel URL (zero CORS issues, full WebSocket + ML + simulation support).
- With -BackendOnly, exposes only /api/* and /ws/simulation for a deployed Vercel frontend.
#>
param(
    [int]$Port = 8000,
    [switch]$BackendOnly,
    [string]$CorsOriginRegex = "^https://[a-z0-9-]+\\.vercel\\.app$"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Cloudflared = Get-Command cloudflared -ErrorAction SilentlyContinue

if (-not $Cloudflared) {
    $LocalExe = Join-Path $ProjectRoot ".tools\cloudflared.exe"
    if (Test-Path $LocalExe) {
        $Cloudflared = @{ Source = $LocalExe }
    } else {
        Write-Error "cloudflared not found. Install via 'winget install Cloudflare.cloudflared' or place binary at $LocalExe"
    }
}

$env:OMP_NUM_THREADS = "1"
$env:OPENBLAS_NUM_THREADS = "1"
$env:MKL_NUM_THREADS = "1"
$env:TRUSTCHAIN_CORS_ORIGIN_REGEX = $CorsOriginRegex

if ($BackendOnly) {
    $env:TRUSTCHAIN_SERVE_FRONTEND = "0"
    Write-Host "[TrustChain V2] Starting backend-only API+WS server on 127.0.0.1:$Port..."
} else {
    $DistIndex = Join-Path $ProjectRoot "frontend\dist\index.html"
    if (-not (Test-Path $DistIndex)) {
        Write-Host "[TrustChain V2] Building frontend/dist first..."
        Push-Location (Join-Path $ProjectRoot "frontend")
        npm run build
        Pop-Location
    }
    $env:TRUSTCHAIN_SERVE_FRONTEND = "1"
    Write-Host "[TrustChain V2] Starting full-stack server on 127.0.0.1:$Port..."
}

$BackendProc = Start-Process -FilePath "python" `
    -ArgumentList "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "$Port" `
    -WorkingDirectory $ProjectRoot `
    -PassThru -NoNewWindow

try {
    Write-Host "[TrustChain V2] Waiting for /api/health..."
    $Healthy = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $Resp = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 2
            if ($Resp.StatusCode -eq 200) {
                $Healthy = $true
                break
            }
        } catch {}
    }
    if (-not $Healthy) {
        throw "Backend failed to become healthy on port $Port"
    }
    Write-Host "[TrustChain V2] Backend ready! Starting Cloudflare Quick Tunnel (Ctrl+C to stop)..."
    & $Cloudflared.Source tunnel --url "http://127.0.0.1:$Port"
} finally {
    if ($BackendProc -and -not $BackendProc.HasExited) {
        Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
