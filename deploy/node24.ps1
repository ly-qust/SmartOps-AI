# Dot-source from a PowerShell process to use the project-local Node.js SDK.
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$version = (Get-Content "$project/frontend/.node-version" -Raw).Trim()
if ($version -ne '24.24.0') { throw 'Review the Node archive checksum before changing versions' }
$directory = "$project/.local/tools"
$name = "node-v$version-win-x64"
$zip = "$directory/$name.zip"
$expected = '97cde0e6f2bfc44422cdb37ea507ca06f257b8bd70852ee532d44684e46561fc'
if (-not (Test-Path -LiteralPath "$directory/$name/node.exe")) {
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
    curl.exe -fSL --silent --show-error --max-time 180 --retry 2 "https://nodejs.org/dist/v$version/$name.zip" -o $zip
    if ($LASTEXITCODE -ne 0 -or (Get-FileHash $zip -Algorithm SHA256).Hash -ne $expected) {
        throw 'Node.js download or SHA256 verification failed'
    }
    Expand-Archive -LiteralPath $zip -DestinationPath $directory
}
$env:Path = "$directory/$name;$env:Path"
if ((node.exe --version) -ne "v$version") { throw 'Unexpected node version' }
$env:npm_config_registry = 'https://registry.npmjs.org/'
$env:npm_config_cache = "$project/.local/npm-cache"
Write-Output "Node $(node.exe --version) / npm $(npm.cmd --version)"
