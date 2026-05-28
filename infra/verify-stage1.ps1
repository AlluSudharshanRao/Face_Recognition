# Stage 1 gate checks: pgvector, Redis PING, MinIO put/get, Kafka produce/consume.
# Run from repository root:
#   pwsh -File infra/verify-stage1.ps1

$ErrorActionPreference = "Stop"

$ComposeFile = Join-Path $PSScriptRoot "docker-compose.yml"
if (-not (Test-Path $ComposeFile)) {
  throw "Expected infra/docker-compose.yml next to this script."
}

function Compose {
  param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Args)
  & docker compose -f $ComposeFile @Args
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "==> compose ps"
Compose ps

Write-Host "==> Postgres: pgvector extension present"
$vectorExists = (Compose exec -T postgres psql -U app -d app -tAc "SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'vector');").Trim()
if ($vectorExists -ne "t") { throw "pgvector extension not found (expected 't', got '$vectorExists')." }
Write-Host "    OK"

Write-Host "==> Redis: PING"
$pong = (Compose exec -T redis redis-cli ping).Trim()
if ($pong -ne "PONG") { throw "Redis PING failed (expected PONG, got '$pong')." }
Write-Host "    OK"

Write-Host "==> MinIO: put + get via mc"
$mcScript = @'
set -e
mc alias set local http://minio:9000 minioadmin minioadmin
echo stage1-verify | mc pipe local/frames-raw/stage1-verify.txt
mc cat local/frames-raw/stage1-verify.txt | { read -r line; [ "$line" = "stage1-verify" ]; }
'@

# Reuse the minio/mc image but override its entrypoint.
& docker compose -f $ComposeFile run --rm --no-deps --entrypoint /bin/sh minio-init -c $mcScript
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "    OK"

Write-Host "==> Redpanda/Kafka: produce + consume on frames.incoming"
$payload = "stage1-kafka-" + [Guid]::NewGuid().ToString("N")

# Produce one message inside the container to avoid Windows stdin quirks.
$produceOut = & docker compose -f $ComposeFile exec -T redpanda /bin/sh -lc "printf '%s\n' '$payload' | rpk topic produce frames.incoming --brokers 127.0.0.1:9092"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# Consume from the same partition we produced to, to avoid cross-partition ambiguity.
$m = [regex]::Match($produceOut, "partition\s+(?<p>\d+)")
if (-not $m.Success) { throw "Could not parse produced partition from output: $produceOut" }
$p = $m.Groups["p"].Value

$consumed = & docker compose -f $ComposeFile exec -T redpanda /bin/sh -lc "rpk topic consume frames.incoming --brokers 127.0.0.1:9092 -p $p -n 1 -o -1 -f '%v\n'" 2>$null
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($consumed -notmatch [regex]::Escape($payload)) {
  throw "Kafka consume did not include expected payload '$payload'. Output: $consumed"
}
Write-Host "    OK"

Write-Host "verify-stage1: all checks passed."

