param(
    [switch]$NoBuild
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

New-Item -ItemType Directory -Force -Path "data", "data/sessions", "data/screenshots", "backups" | Out-Null

if ($NoBuild) {
    docker compose up -d --remove-orphans
} else {
    docker compose up -d --build --remove-orphans
}

docker compose ps
Write-Host ""
$port = if ($env:API_PORT) { $env:API_PORT } else { "8000" }
Write-Host "Home: http://localhost:$port/"
Write-Host "Health: http://localhost:$port/health"
Write-Host "OpenAPI: http://localhost:$port/docs"
