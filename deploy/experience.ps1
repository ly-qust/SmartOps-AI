# Local by default. Only explicit Course uses the fixed Qwen requests.
[CmdletBinding()]
param([switch]$Smoke,[switch]$Course,[switch]$Rehearse)
if (@($Smoke,$Course,$Rehearse).Where({$_}).Count -gt 1) { throw 'Choose only one mode.' }
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$version = (Get-Content (Join-Path $root 'frontend/.node-version') -Raw).Trim()
foreach ($part in @(".local/tools/node-v$version-win-x64/node.exe",'.local/tls/server.pem','.local/tls/server.key','.local/tls/ca.pem','frontend/node_modules/.bin/vite.cmd','backend/.venv/Scripts/python.exe')) {
    if (-not (Test-Path -LiteralPath (Join-Path $root $part) -PathType Leaf)) { throw "Missing local prerequisite: $part" }
}
$vars = @('Path','npm_config_registry','npm_config_cache','NODE_OPTIONS','DEBUG','PWDEBUG','NODE_DEBUG','NODE_DEBUG_NATIVE','SSLKEYLOGFILE','PYTEST_ADDOPTS','PYTEST_PLUGINS','PYTEST_DISABLE_PLUGIN_AUTOLOAD')
$original = @{}
foreach ($var in $vars) { $original[$var] = [Environment]::GetEnvironmentVariable($var,'Process') }
try {
    foreach ($key in 'NODE_OPTIONS','DEBUG','PWDEBUG','NODE_DEBUG','NODE_DEBUG_NATIVE','SSLKEYLOGFILE','PYTEST_ADDOPTS','PYTEST_PLUGINS') {
        [Environment]::SetEnvironmentVariable($key,$null,'Process')
    }
    if ($Course) {
        & (Join-Path $PSScriptRoot 'qwen-trial.ps1') -Mode LedgerCheck
        if ($LASTEXITCODE -ne 0) { throw 'Ledger preflight failed. No build, database or model started.' }
    }
    . (Join-Path $PSScriptRoot 'node24.ps1')
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
    $mode = if ($Course) { 'course' } elseif ($Rehearse) { 'rehearse' } elseif ($Smoke) { 'smoke' } else { 'interactive' }
    Push-Location (Join-Path $root 'agent')
    try {
        wsl.exe -d Ubantu2 --exec ../.local/agent-linux/bin/python -B -c 'import os,sys; from smartops_agent.sampler import Sampler; sys.exit(not os.geteuid())'
        if ($LASTEXITCODE -ne 0) { throw 'Non-root WSL sampler required.' }
        foreach ($tool in 'ps','df','free','ss','uptime') {
            wsl.exe -d Ubantu2 --exec /usr/bin/test -x "/usr/bin/$tool"
            if ($LASTEXITCODE -ne 0) { throw "Missing /usr/bin/$tool" }
        }
        Set-Location (Join-Path $root 'frontend')
        npm.cmd --offline run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
        Set-Location (Join-Path $root 'backend')
        $scratch = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
        & .\.venv\Scripts\python.exe -I -B -X utf8 -m pytest -p anyio.pytest_plugin -p no:cacheprovider --basetemp $scratch --isolated-mysql --experience $mode -q -s --tb=no tests/isolated_experience.py
        if ($LASTEXITCODE -ne 0) { throw 'Isolated experience stopped unexpectedly. See safe stage above.' }
    } finally {
        Pop-Location
    }
} finally {
    foreach ($var in $vars) { [Environment]::SetEnvironmentVariable($var,$original[$var],'Process') }
}
