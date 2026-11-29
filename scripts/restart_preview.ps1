<#
.SYNOPSIS
Restart TrustChain V2 FastAPI backend + Cloudflare Quick Tunnel and update Vercel VITE_API_BASE.

.DESCRIPTION
1. Starts the local FastAPI backend on 127.0.0.1:$Port with CORS configured for $VercelUrl.
2. Launches cloudflared Quick Tunnel and captures the newly assigned trycloudflare.com URL.
3. If Vercel CLI is authenticated and linked in frontend/, automatically updates VITE_API_BASE
   for production and redeploys; otherwise prints the exact URL to paste into Vercel -> Settings -> Environment Variables.
#>
param(
    [int]$Port = 8000,
    [string]$VercelUrl = "https://trust-chain-drab.vercel.app",
    [switch]$SkipVercelUpdate
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $ProjectRoot "frontend"

$Cloudflared = Get-Command cloudflared -ErrorAction SilentlyContinue
$CloudflaredExe = if ($Cloudflared) { $Cloudflared.Source } else { Join-Path $ProjectRoot ".tools\cloudflared.exe" }
if (-not (Test-Path $CloudflaredExe)) {
    Write-Error "cloudflared not found. Place it at $ProjectRoot\.tools\cloudflared.exe or install via winget."
}

$env:OMP_NUM_THREADS = "1"
$env:OPENBLAS_NUM_THREADS = "1"
$env:MKL_NUM_THREADS = "1"
$env:TRUSTCHAIN_SERVE_FRONTEND = "0"
$env:TRUSTCHAIN_CORS_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173,$VercelUrl"
$env:TRUSTCHAIN_CORS_ORIGIN_REGEX = "^https://[a-z0-9-]+\.vercel\.app$"

Write-Host "[1/3] Starting FastAPI backend on 127.0.0.1:$Port..."
$BackendProc = Start-Process -FilePath "python" `
    -ArgumentList "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "$Port" `
    -WorkingDirectory $ProjectRoot `
    -PassThru -NoNewWindow

$TunnelLog = Join-Path $env:TEMP ("trustchain_tunnel_" + [guid]::NewGuid().ToString("N") + ".log")
$TunnelProc = $null

try {
    $Healthy = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 2
            if ($r.StatusCode -eq 200) { $Healthy = $true; break }
        } catch {}
    }
    if (-not $Healthy) {
        throw "Backend failed to become healthy on port $Port"
    }

    Write-Host "[2/3] Starting Cloudflare Quick Tunnel..."
    $TunnelProc = Start-Process -FilePath $CloudflaredExe `
        -ArgumentList "tunnel", "--url", "http://127.0.0.1:$Port", "--no-autoupdate" `
        -RedirectStandardError $TunnelLog `
        -PassThru -NoNewWindow

    $TunnelUrl = $null
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Path $TunnelLog) {
            $text = Get-Content $TunnelLog -Raw -ErrorAction SilentlyContinue
            if ($text -match "https://[a-z0-9-]+\.trycloudflare\.com") {
                $TunnelUrl = $Matches[0]
                break
            }
        }
    }
    if (-not $TunnelUrl) {
        throw "Timed out waiting for trycloudflare.com URL. Check log: $TunnelLog"
    }

    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Green
    Write-Host "Backend Tunnel URL : $TunnelUrl" -ForegroundColor Green
    Write-Host "Frontend URL       : $VercelUrl" -ForegroundColor Green
    Write-Host "============================================================" -ForegroundColor Green

    if (-not $SkipVercelUpdate) {
        Write-Host "[3/3] Checking Vercel CLI authentication for auto-update..."
        $LoggedIn = $false
        try {
            $null = cmd /c "npx --yes vercel whoami 2>NUL"
            if ($LASTEXITCODE -eq 0) { $LoggedIn = $true }
        } catch {}

        if ($LoggedIn -and (Test-Path (Join-Path $FrontendDir ".vercel\project.json"))) {
            Push-Location $FrontendDir
            try {
                cmd /c "npx --yes vercel env rm VITE_API_BASE production -y >NUL 2>&1"
                $TunnelUrl | npx --yes vercel env add VITE_API_BASE production
                npx --yes vercel --prod
                Write-Host "[3/3] Vercel VITE_API_BASE updated and production redeployed!" -ForegroundColor Green
            } finally {
                Pop-Location
            }
        } else {
            Write-Host "[3/3] Vercel CLI is not logged in or frontend/.vercel is not linked yet." -ForegroundColor Yellow
            Write-Host "      Update VITE_API_BASE in Vercel Dashboard -> Settings -> Environment Variables to:"
            Write-Host "      $TunnelUrl" -ForegroundColor Cyan
            Write-Host "      Then click Redeploy (or run 'npx vercel login' & 'npx vercel link' in frontend/)."
        }
    }

    Write-Host ""
    Write-Host "Preview is running. Press Ctrl+C to stop backend and tunnel."
    while (-not $BackendProc.HasExited -and -not $TunnelProc.HasExited) {
        Start-Sleep -Seconds 2
    }
} finally {
    if ($TunnelProc -and -not $TunnelProc.HasExited) { Stop-Process -Id $TunnelProc.Id -Force -ErrorAction SilentlyContinue }
    if ($BackendProc -and -not $BackendProc.HasExited) { Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue }
    Remove-Item $TunnelLog -Force -ErrorAction SilentlyContinue
}
