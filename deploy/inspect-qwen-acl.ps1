# Metadata only. No Python, database queries, credential prompts, elevation or ACL changes.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
"User = $($identity.Name); SID = $($identity.User.Value); elevated admin = $($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator))"
$root = Split-Path -Parent $PSScriptRoot
$parent = Join-Path $root '.local'
$directory = Join-Path $parent 'qwen-m42'
$ledger = Join-Path $directory 'attempts.sqlite3'
foreach ($path in @($parent,$directory,$ledger)) {
    "Path = $path"
    try {
        $item = Get-Item -Force -LiteralPath $path
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            'Reparse point detected. Stopping.'
            exit 2
        }
    } catch {
        "Metadata unavailable: $($_.Exception.GetType().Name)"
        exit 2
    }
    try {
        $acl = Get-Acl -LiteralPath $path
        "Owner = $($acl.Owner); owner SID = $($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value); inheritance disabled = $($acl.AreAccessRulesProtected)"
        $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]) | ForEach-Object {
            "  $($_.IdentityReference.Value) $($_.AccessControlType) $($_.FileSystemRights) inherited=$($_.IsInherited) flags=$($_.InheritanceFlags)/$($_.PropagationFlags)"
        }
    } catch {
        "ACL unavailable: $($_.Exception.GetType().Name)"
    }
}
# Open existing file for read access only, close immediately without reading a byte.
try {
    $handle = [IO.File]::Open($ledger,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::None)
    $handle.Dispose()
    'Exclusive read open OK. No sharing conflict at this instant.'
} catch {
    $code = $_.Exception.GetBaseException().HResult -band 65535
    "Read open failed: Win32 $code (5 access denied; 32 sharing violation; 33 lock violation)."
    exit 2
}
