# Verify MLflow, Prometheus, and Grafana (after docker compose up).
# Usage: powershell -ExecutionPolicy Bypass -File infra/verify-observability.ps1

$ErrorActionPreference = "Stop"

function Test-HttpOk($url, $label) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 10
        if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 400) {
            Write-Host "OK  $label ($url)"
            return $true
        }
        Write-Host "FAIL $label status $($r.StatusCode)"
        return $false
    } catch {
        Write-Host "FAIL $label $_"
        return $false
    }
}

$ok = $true
$ok = (Test-HttpOk "http://localhost:5000/health" "MLflow") -and $ok
$ok = (Test-HttpOk "http://localhost:9090/-/healthy" "Prometheus") -and $ok
$ok = (Test-HttpOk "http://localhost:3000/api/health" "Grafana") -and $ok
$ok = (Test-HttpOk "http://localhost:9000/minio/health/live" "MinIO") -and $ok

if (-not $ok) {
    Write-Host ""
    Write-Host "Some checks failed. Ensure: docker compose -f infra/docker-compose.yml up -d"
    exit 1
}

Write-Host ""
Write-Host "Observability stack is up."
Write-Host "  MLflow:     http://localhost:5000"
Write-Host "  Prometheus: http://localhost:9090"
Write-Host "  Grafana:    http://localhost:3000  (admin / admin)"
Write-Host "  MinIO:      http://localhost:9001"
Write-Host ""
Write-Host "Start fr_ingest and fr_worker on the host, then open Grafana dashboard 'Face recognition pipeline'."
