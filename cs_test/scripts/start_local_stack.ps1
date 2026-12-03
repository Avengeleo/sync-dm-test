# Start the local private-assistant BI chain: etcd -> kafka -> assistant-srv -> assistant-gateway
# deps
#   - etcd.exe, Kafka 3.7.2, JDK 17 (kafka started via java -cp to avoid the Windows .bat long-CLASSPATH issue)
#   - MongoDB rs0 (27017) and Redis (6379) already running
#   - binaries built as described in README (local integration section)
# Idempotent: components whose port is already listening are skipped.
# Usage:powershell -ExecutionPolicy Bypass -File cs_test\scripts\start_local_stack.ps1

param(
    [string]$Root = 'C:\Users\bryan\tools\cs-local',
    [string]$EtcdExe = 'C:\Users\bryan\tools\etcd\etcd-v3.5.16-windows-amd64\etcd.exe',
    [string]$KafkaDir = 'C:\Users\bryan\tools\kafka_2.13-3.7.2',
    [string]$JavaExe = 'C:\Users\bryan\tools\jdk17-ms\jdk-17.0.21.1+2\bin\java.exe',
    [string]$GatewayToken = 'cs-local-selftest-internal-token'
)

$ErrorActionPreference = 'Stop'
$logs = Join-Path $Root 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null

function Test-Port([int]$port) {
    [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

function Wait-Port([int]$port, [int]$seconds) {
    for ($i = 0; $i -lt $seconds; $i++) {
        if (Test-Port $port) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Start-Bg([string]$file, [string[]]$arguments, [string]$name, [string]$workdir) {
    Start-Process -FilePath $file -ArgumentList $arguments -WorkingDirectory $workdir `
        -RedirectStandardOutput (Join-Path $logs "$name.out.log") `
        -RedirectStandardError (Join-Path $logs "$name.err.log") -WindowStyle Hidden
}

# 1. etcd
if (Test-Port 2379) { Write-Output 'etcd: already running' } else {
    Start-Bg $EtcdExe @('--data-dir', (Join-Path $Root 'etcd-data'), '--listen-client-urls', 'http://127.0.0.1:2379',
        '--advertise-client-urls', 'http://127.0.0.1:2379', '--listen-peer-urls', 'http://127.0.0.1:2380') 'etcd' $Root
    if (-not (Wait-Port 2379 15)) { throw 'etcd failed to start, see logs\etcd.err.log' }
    Write-Output 'etcd: started'
}

# 2. kafka (KRaft single node; storage is formatted once and reused)
if (Test-Port 9092) { Write-Output 'kafka: already running' } else {
    $cp = Join-Path $KafkaDir 'libs\*'
    Start-Bg $JavaExe @('-Xmx512M', '-Xms256M', '-cp', $cp, 'kafka.Kafka', (Join-Path $Root 'kafka-server.properties')) 'kafka' $KafkaDir
    if (-not (Wait-Port 9092 90)) { throw 'kafka failed to start, see logs\kafka.err.log' }
    Write-Output 'kafka: started'
}

# 3. assistant-srv (CS_LOCAL_ADVERTISE=127.0.0.1: advertise loopback, avoids the VPN NIC address that is unreachable from this host)
$srvRunning = Get-Process -Name 'assistant-srv-local' -ErrorAction SilentlyContinue
if ($srvRunning) { Write-Output 'assistant-srv: already running' } else {
    $env:CS_LOCAL_ADVERTISE = '127.0.0.1'
    Start-Bg (Join-Path $Root 'bin\assistant-srv-local.exe') @('-conf', (Join-Path $Root 'assistant-srv.yaml')) 'assistant-srv' $Root
    Remove-Item Env:CS_LOCAL_ADVERTISE -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 10
    Write-Output 'assistant-srv: started'
}

# 4. assistant-gateway
if (Test-Port 3810) { Write-Output 'assistant-gateway: already running' } else {
    Start-Bg (Join-Path $Root 'bin\assistant-gateway.exe') @('-conf', (Join-Path $Root 'assistant-gateway.yaml')) 'assistant-gateway' $Root
    if (-not (Wait-Port 3810 20)) { throw 'assistant-gateway failed to start, see logs\assistant-gateway.err.log' }
    Write-Output 'assistant-gateway: started'
}

Write-Output ''
Write-Output "ready. gateway: http://127.0.0.1:3810 internal token: $GatewayToken"
Write-Output 'run tests:'
Write-Output '  $env:CS_GATEWAY_BASE_URL="http://127.0.0.1:3810"; $env:CS_INTERNAL_TOKEN="<>"; $env:CS_ADMIN_ID="1001"; $env:CS_SUPER_ADMIN_ID="1000"'
Write-Output '  .venv\Scripts\python.exe -m pytest -m cs'


