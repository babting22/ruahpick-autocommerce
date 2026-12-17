# Auto-Commerce Studio — External HTTPS Access Launcher (Cloudflare Tunnel)
# Exposes local http://127.0.0.1:3000 (which proxies /api/* to FastAPI :8000)
# over a free HTTPS URL while keeping your static home IP for Naver Commerce API.

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$ToolsDir = Join-Path $RepoRoot "tools"
$CloudflaredExe = Join-Path $ToolsDir "cloudflared.exe"

New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null

if (-not (Test-Path $CloudflaredExe)) {
    Write-Host "[1/2] Downloading official Cloudflare Tunnel binary (cloudflared.exe)..." -ForegroundColor Cyan
    $downloadUrl = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
    Invoke-WebRequest -Uri $downloadUrl -OutFile $CloudflaredExe -UseBasicParsing
    Write-Host "Downloaded to $CloudflaredExe" -ForegroundColor Green
}

Write-Host "[2/2] Starting Cloudflare HTTPS Tunnel -> http://127.0.0.1:3000" -ForegroundColor Cyan
Write-Host "Keep this window open while accessing from phone or external PC." -ForegroundColor Yellow
& $CloudflaredExe tunnel --url http://127.0.0.1:3000 --no-autoupdate
