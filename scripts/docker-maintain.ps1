param(
    [ValidateSet("status", "logs", "restart", "stop", "start", "migrate", "backup", "prune")]
    [string]$Action = "status",

    [ValidateSet("api", "worker", "postgres", "redis", "all")]
    [string]$Service = "all"
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Compose-ServiceArgs {
    if ($Service -eq "all") {
        return @()
    }
    return @($Service)
}

switch ($Action) {
    "status" {
        docker compose ps
    }
    "logs" {
        $args = Compose-ServiceArgs
        docker compose logs -f --tail=200 @args
    }
    "restart" {
        $args = Compose-ServiceArgs
        docker compose restart @args
    }
    "stop" {
        docker compose stop
    }
    "start" {
        docker compose up -d
    }
    "migrate" {
        docker compose run --rm migrate
    }
    "backup" {
        New-Item -ItemType Directory -Force -Path "backups" | Out-Null
        $timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
        $file = "backups/shuju2_$timestamp.sql"
        docker compose exec -T postgres sh -lc 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' |
            Out-File -FilePath $file -Encoding utf8
        Write-Host "Backup written to $file"
    }
    "prune" {
        docker image prune -f
    }
}
