# Local interactive console. Local only unless explicitly configured.
[CmdletBinding()]
param([switch]$Init,[switch]$Stop,[switch]$Qwen,[ValidateRange(4,7)][int]$CallLimit,[switch]$AllowTranscript)
$modeArgs = @('start')
if ($Qwen) {
    if ($Init -or $Stop -or !$PSBoundParameters.ContainsKey('CallLimit')) { throw 'Use -Qwen with an explicit cumulative -CallLimit only when approved.' }
    $source = if ($AllowTranscript) { 'speech' } else { 'text' }
    $modeArgs = @('qwen',"$CallLimit",$source)
} elseif ($AllowTranscript -or $PSBoundParameters.ContainsKey('CallLimit')) {
    throw 'Model options require -Qwen.'
}
if ($Init -and $Stop) { throw 'Choose only one operation.' }
if ([Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(544)) { throw "Run in a normal Windows console." }
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$homeDir = Join-Path $root '.local\m45-product'
if (!(Test-Path -LiteralPath (Join-Path $homeDir 'container') -PathType Leaf)) { throw 'Existing isolated instance required.' }
if ($Stop) {
    [IO.File]::WriteAllText((Join-Path $homeDir 'stop.request'),[guid]::NewGuid().ToString())
    $lockFile = Join-Path $homeDir 'lock'
    for ($i=0; $i -lt 40; $i++) {
        try {
            $lock = [IO.File]::Open($lockFile,'Open','ReadWrite','ReadWrite')
            try {
                $lock.Lock(0,1)
                $lock.Unlock(0,1)
                Write-Host 'Portal stopped. MySQL volume retained.'
                return
            } finally { $lock.Dispose() }
        } catch [IO.IOException] { Start-Sleep -Milliseconds 500 }
    }
    throw 'Still locked. Wait for the original console to exit.'
}
if ($Init) {
    Push-Location (Join-Path $root 'backend')
    try {
        & .\.venv\Scripts\python.exe -I -B -X utf8 ..\deploy\portal.py init
        if ($LASTEXITCODE -ne 0) { throw 'Account setup did not finish.' }
    } finally { Pop-Location }
    return
}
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
    Push-Location (Join-Path $root 'agent')
    try {
        wsl.exe -d Ubantu2 --exec ../.local/agent-linux/bin/python -B -c 'import os,sys; from smartops_agent.sampler import Sampler; sys.exit(not os.geteuid())'
        if ($LASTEXITCODE -ne 0) { throw 'Non-root WSL sampler required.' }
        foreach ($tool in 'ps','df','free','ss','uptime') {
            wsl.exe -d Ubantu2 --exec /usr/bin/test -x "/usr/bin/$tool"
            if ($LASTEXITCODE -ne 0) { throw "Missing /usr/bin/$tool" }
        }
        Set-Location (Join-Path $root 'frontend')
        npm.cmd --offline run build -- --outDir ../.local/m45-product/www
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
        Set-Location (Join-Path $root 'backend')
        & .\.venv\Scripts\python.exe -I -B -X utf8 ..\deploy\portal.py @modeArgs
        if ($LASTEXITCODE -ne 0) { throw 'Portal stopped unexpectedly.' }
    } finally {
        Pop-Location
    }
} finally {
    foreach ($var in $vars) { [Environment]::SetEnvironmentVariable($var,$original[$var],'Process') }
}
