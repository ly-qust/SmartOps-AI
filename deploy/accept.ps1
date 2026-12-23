# Persistent M4 acceptance. Live requires an interactive key and individual approval.
[CmdletBinding()]
param([switch]$Live,[switch]$Console)
if ($Console -and $Live) { throw 'Console is local only. Choose one mode.' }
if ([Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(544)) { throw "Run in a normal Windows console." }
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
    . (Join-Path $PSScriptRoot 'node24.ps1')
    $mode = if ($Console) { 'console' } elseif ($Live) { 'live' } else { 'smoke' }
    Push-Location (Join-Path $root 'agent')
    try {
        wsl.exe -d Ubantu2 --exec ../.local/agent-linux/bin/python -B -c 'import os,sys; from smartops_agent.sampler import Sampler; sys.exit(not os.geteuid())'
        if ($LASTEXITCODE -ne 0) { throw 'Non-root WSL sampler required.' }
        foreach ($tool in 'ps','df','free','ss','uptime') {
            wsl.exe -d Ubantu2 --exec /usr/bin/test -x "/usr/bin/$tool"
            if ($LASTEXITCODE -ne 0) { throw "Missing /usr/bin/$tool" }
        }
        Set-Location (Join-Path $root 'frontend')
        if ($Console) { npm.cmd --offline run build -- --outDir ../.local/console-dist }
        else { npm.cmd --offline run build }
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
        Set-Location (Join-Path $root 'backend')
        & .\.venv\Scripts\python.exe -I -B -X utf8 ..\deploy\accept.py $mode
        if ($LASTEXITCODE -ne 0) { throw 'M4 acceptance stopped. Do not repeat paid requests.' }
    } finally {
        Pop-Location
    }
} finally {
    foreach ($var in $vars) { [Environment]::SetEnvironmentVariable($var,$original[$var],'Process') }
}
