# 仅在当前 Windows 控制台启动独立实验进程。脚本不接收、不记录凭据。
[CmdletBinding()]
param([ValidateSet('Plan','Check','LedgerCheck','Status','One','Run','ReviewOne','Essentials')][string]$Mode = 'Plan')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw '未找到 backend 的项目 Python 环境。'
}
$entry = 'import sys; sys.path.insert(0,sys.argv.pop(1)); from app.qwen_trial import main; sys.exit(main())'
if ($Mode -eq 'Essentials') {
    $Mode = 'Essentials'
    docker version --format '{{.Server.Version}}'
    if ($LASTEXITCODE -ne 0) { throw '请先检查本机 Docker 引擎。' }
    wsl.exe -d Ubuntu --exec python3 -I -B -c 'import os,sys; sys.exit(not os.geteuid())'
    if ($LASTEXITCODE -ne 0) { throw '请检查 Ubuntu 非 root 账号。' }
    wsl.exe -d Ubuntu --exec /usr/bin/test -x /usr/bin/ps
    if ($LASTEXITCODE -ne 0) { throw '请先检查 Ubuntu 非 root 账号和 ps。' }
}
& $python -I -B -X utf8 -c $entry $backend $Mode
if ($Mode -eq 'Essentials' -and $LASTEXITCODE -eq 0) {
    # Key 所在进程已结束。隔离验证只读工具分类，禁止回送结果。
    Push-Location $backend
    try {
        & $python -B -X utf8 -m pytest -p no:cacheprovider --isolated-mysql -q -s --tb=short tests/isolated_essentials.py
    } finally {
        Pop-Location
    }
}
exit $LASTEXITCODE
