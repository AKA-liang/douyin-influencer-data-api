param(
    [ValidateSet("status", "logs", "restart", "stop", "start", "migrate", "backup", "prune", "slim-rollout")]
    [string]$Action = "status",

    [ValidateSet("api", "douyin-worker", "browser", "migrate", "postgres", "redis", "all")]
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
        $args = Compose-ServiceArgs
        docker compose stop @args
    }
    "start" {
        $args = Compose-ServiceArgs
        docker compose up -d --remove-orphans @args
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
    "slim-rollout" {
        if ($Service -ne "all") {
            throw "slim-rollout is a stack-wide operation; use -Service all."
        }

        Write-Host "Stopping API and the retained worker..."
        docker compose stop api douyin-worker

        # The old Chanmama worker is no longer part of the Compose file, so remove
        # any container left behind by an earlier deployment before migration.
        $composeConfig = docker compose config --format json | ConvertFrom-Json
        $projectName = $composeConfig.name
        $legacyWorkerIds = @(
            docker ps -aq `
                --filter "label=com.docker.compose.project=$projectName" `
                --filter "label=com.docker.compose.service=worker"
        )
        if ($legacyWorkerIds.Count -gt 0) {
            docker rm -f $legacyWorkerIds
        }

        Write-Host "Clearing the dedicated Redis DB0/DB1/DB2 databases..."
        foreach ($database in 0, 1, 2) {
            docker compose exec -T redis redis-cli -n $database FLUSHDB
        }

        Write-Host "Running the irreversible database cleanup migration..."
        docker compose run --rm migrate

        Write-Host "Starting the retained stack and removing orphans..."
        docker compose up -d --remove-orphans
        docker compose ps
    }
}
