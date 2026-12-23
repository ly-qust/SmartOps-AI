# Isolated web lab only. The key is read by the Python console, never by PowerShell.
[CmdletBinding()]
param([switch]$Live, [switch]$Local)
if ($Live -and $Local) { throw 'Choose only one Web mode.' }
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'node24.ps1')
$backend = Join-Path (Split-Path -Parent $PSScriptRoot) 'backend'
Push-Location $backend
try {
    wsl.exe -d Ubuntu --exec python3 -I -B -c 'import os,sys; sys.exit(not os.geteuid())'
    if ($LASTEXITCODE -ne 0) { throw 'Non-root WSL Ubuntu required.' }
    wsl.exe -d Ubuntu --exec /usr/bin/test -x /usr/bin/ps
    if ($LASTEXITCODE -ne 0) { throw 'Missing ps.' }
    $options = @('--basetemp', (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())))
    if ($Local) {
        foreach ($tool in 'free','ss','uptime','df') {
            wsl.exe -d Ubuntu --exec /usr/bin/test -x "/usr/bin/$tool"
            if ($LASTEXITCODE -ne 0) { throw "Missing /usr/bin/$tool." }
        }
        $options += '--web-ps-local'
    }
    if ($Live) { $options += '--web-ps-live' }
    & .\.venv\Scripts\python.exe -B -X utf8 -m pytest -p no:cacheprovider --isolated-mysql -q -s --tb=short tests/isolated_web_ps.py @options
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $code
