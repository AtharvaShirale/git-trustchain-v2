[CmdletBinding()]
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 5173
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv-v4\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) {
    throw 'Install the V4 virtual environment as described in docs/V4_LOCAL_WEBSITE.md.'
}
if (!(Test-Path -LiteralPath (Join-Path $root 'frontend\dist\index.html'))) {
    throw 'Build the frontend with npm run build before starting the combined preview.'
}
$previous = [Environment]::GetEnvironmentVariable('BANK_PORT', 'Process')
try {
    [Environment]::SetEnvironmentVariable('BANK_PORT', [string]$Port, 'Process')
    & $python -B (Join-Path $root 'v4\server.py')
    exit $LASTEXITCODE
} finally {
    [Environment]::SetEnvironmentVariable('BANK_PORT', $previous, 'Process')
}
