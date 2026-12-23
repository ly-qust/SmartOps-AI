# Optional local-only runtime. Fetches public artifacts only during setup.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$private = Join-Path $root '.local'
$python = Join-Path $root 'backend\.venv\Scripts\python.exe'
$model = 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17'
$archive = Join-Path $private 'sensevoice-zh.tar.bz2'
$lib = Join-Path $private 'asr-lib'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Missing project Python.' }
if (!(Test-Path -LiteralPath $archive)) {
    curl.exe --proto '=https' --proto-redir '=https' -fsSL --max-time 600 "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2" -o $archive
    if ($LASTEXITCODE) { throw 'Model download failed.' }
}
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne '7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e') {
    throw 'Downloaded artifact differs from pinned version.'
}
if (!(Test-Path -LiteralPath (Join-Path $private $model))) {
    tar.exe -xkf $archive -C $private "$model/model.int8.onnx" "$model/tokens.txt" "$model/LICENSE" "$model/README.md"
    if ($LASTEXITCODE) { throw 'Model extraction failed.' }
}
if (!(Test-Path -LiteralPath $lib)) {
    uv pip install --python $python --target $lib --only-binary :all: --index-url https://pypi.org/simple sherpa-onnx==1.12.29 sherpa-onnx-core==1.12.29 numpy==2.3.5
    if ($LASTEXITCODE) { throw 'Local dependency installation failed.' }
}
$worker = Join-Path $root 'backend\app\sensevoice_worker.py'
& $python -I -B -c 'import subprocess,sys; sys.exit(subprocess.run([sys.executable,sys.argv[1]],input=bytes(32000),capture_output=True,timeout=12).returncode)' $worker
if ($LASTEXITCODE) { throw 'Local recognizer check failed.' }
Write-Host 'SenseVoice ready.'
