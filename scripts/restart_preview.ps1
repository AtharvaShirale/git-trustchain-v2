<#
.SYNOPSIS
Self-healing TrustChain V2 backend + Cloudflare Tunnel watchdog with automatic Vercel sync.

.DESCRIPTION
1. Starts (and monitors) the local FastAPI backend on 127.0.0.1:$Port with CORS configured for $VercelUrl.
2. Starts Cloudflare Quick Tunnel and watches both its stderr log (for "Unauthorized: Tunnel not found")
   and public /api/health reachability.
3. If Wi-Fi drops, PC sleeps, or Cloudflare evicts the Quick Tunnel, automatically restarts the tunnel
   (and backend if needed), updates Vercel VITE_API_BASE (when logged in & linked in frontend/),
   and triggers a production redeploy automatically.
#>
param(
    [int]$Port = 8000,
    [string]$VercelUrl = "https://trust-chain-drab.vercel.app",
    [int]$HealthCheckSeconds = 30,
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

function Start-LocalBackend {
    Write-Host "[Backend] Starting FastAPI on 127.0.0.1:$Port..."
    $proc = Start-Process -FilePath "python" `
        -ArgumentList "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "$Port" `
        -WorkingDirectory $ProjectRoot `
        -PassThru -NoNewWindow

    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 500
        if ($proc.HasExited) { throw "FastAPI exited unexpectedly with code $($proc.ExitCode)" }
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 2
            if ($r.StatusCode -eq 200) {
                Write-Host "[Backend] Healthy on 127.0.0.1:$Port (PID $($proc.Id))." -ForegroundColor Green
                return $proc
            }
        } catch {}
    }
    throw "Backend failed to become healthy on port $Port"
}

function Sync-VercelEnv([string]$TunnelUrl) {
    if ($SkipVercelUpdate) { return }
    $linked = Test-Path (Join-Path $FrontendDir ".vercel\project.json")
    $loggedIn = $false
    try {
        $null = cmd /c "npx --yes vercel whoami 2>NUL"
        if ($LASTEXITCODE -eq 0) { $loggedIn = $true }
    } catch {}

    if ($loggedIn -and $linked) {
        Write-Host "[Vercel] Updating VITE_API_BASE -> $TunnelUrl and redeploying..."
        Push-Location $FrontendDir
        try {
            cmd /c "npx --yes vercel env rm VITE_API_BASE production -y >NUL 2>&1"
            $TunnelUrl | npx --yes vercel env add VITE_API_BASE production
            npx --yes vercel --prod
            Write-Host "[Vercel] Production deployment updated!" -ForegroundColor Green
        } finally {
            Pop-Location
        }
    } else {
        Write-Host "[Vercel] Auto-update skipped (run 'npx vercel login' and 'npx vercel link' once inside frontend/)." -ForegroundColor Yellow
        Write-Host "         Manual VITE_API_BASE: $TunnelUrl" -ForegroundColor Cyan
    }
}

$BackendProc = $null
$TunnelProc = $null
$TunnelLog = $null

try {
    $BackendProc = Start-LocalBackend

    while ($true) {
        $TunnelLog = Join-Path $env:TEMP ("trustchain_tunnel_" + [guid]::NewGuid().ToString("N") + ".log")
        Write-Host "[Tunnel] Launching Cloudflare Quick Tunnel..."
        $TunnelProc = Start-Process -FilePath $CloudflaredExe `
            -ArgumentList "tunnel", "--url", "http://127.0.0.1:$Port", "--no-autoupdate" `
            -RedirectStandardError $TunnelLog `
            -PassThru -NoNewWindow

        $TunnelUrl = $null
        for ($i = 0; $i -lt 40; $i++) {
            Start-Sleep -Milliseconds 500
            if ($TunnelProc.HasExited) { break }
            if (Test-Path $TunnelLog) {
                $text = Get-Content $TunnelLog -Raw -ErrorAction SilentlyContinue
                if ($text -match "https://[a-z0-9-]+\.trycloudflare\.com") {
                    $TunnelUrl = $Matches[0]
                    break
                }
            }
        }

        if (-not $TunnelUrl) {
            Write-Warning "[Tunnel] Failed to obtain trycloudflare.com URL; retrying in 10s..."
            if ($TunnelProc -and -not $TunnelProc.HasExited) { Stop-Process -Id $TunnelProc.Id -Force -ErrorAction SilentlyContinue }
            Remove-Item $TunnelLog -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 10
            continue
        }

        Write-Host "============================================================" -ForegroundColor Green
        Write-Host "Backend Tunnel URL : $TunnelUrl" -ForegroundColor Green
        Write-Host "Frontend URL       : $VercelUrl" -ForegroundColor Green
        Write-Host "============================================================" -ForegroundColor Green
        Sync-VercelEnv $TunnelUrl

        # Watchdog loop: detect dead backend, dead tunnel, evicted tunnel ("Unauthorized: Tunnel not found"), or failed health
        $ConsecutiveFailures = 0
        while ($true) {
            Start-Sleep -Seconds $HealthCheckSeconds

            if (-not $BackendProc -or $BackendProc.HasExited) {
                Write-Warning "[Watchdog] FastAPI stopped; restarting backend..."
                $BackendProc = Start-LocalBackend
            }

            $NeedsTunnelRestart = $false
            if (-not $TunnelProc -or $TunnelProc.HasExited) {
                Write-Warning "[Watchdog] cloudflared exited; restarting tunnel..."
                $NeedsTunnelRestart = $true
            } elseif (Test-Path $TunnelLog) {
                $tail = (Get-Content $TunnelLog -Tail 25 -ErrorAction SilentlyContinue) -join "`n"
                if ($tail -match "Unauthorized: Tunnel not found") {
                    Write-Warning "[Watchdog] Quick Tunnel expired/evicted by Cloudflare; recycling tunnel..."
                    $NeedsTunnelRestart = $true
                }
            }

            if (-not $NeedsTunnelRestart) {
                try {
                    $h = Invoke-WebRequest -Uri "$TunnelUrl/api/health" -UseBasicParsing -TimeoutSec 8
                    if ($h.StatusCode -eq 200) {
                        $ConsecutiveFailures = 0
                    } else {
                        $ConsecutiveFailures++
                    }
                } catch {
                    $ConsecutiveFailures++
                }
                if ($ConsecutiveFailures -ge 3) {
                    Write-Warning "[Watchdog] Public tunnel health failed 3 checks in a row; recycling tunnel..."
                    $NeedsTunnelRestart = $true
                }
            }

            if ($NeedsTunnelRestart) {
                if ($TunnelProc -and -not $TunnelProc.HasExited) { Stop-Process -Id $TunnelProc.Id -Force -ErrorAction SilentlyContinue }
                Remove-Item $TunnelLog -Force -ErrorAction SilentlyContinue
                Start-Sleep -Seconds 3
                break
            }
        }
    }
} finally {
    if ($TunnelProc -and -not $TunnelProc.HasExited) { Stop-Process -Id $TunnelProc.Id -Force -ErrorAction SilentlyContinue }
    if ($BackendProc -and -not $BackendProc.HasExited) { Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue }
    if ($TunnelLog) { Remove-Item $TunnelLog -Force -ErrorAction SilentlyContinue }
}
