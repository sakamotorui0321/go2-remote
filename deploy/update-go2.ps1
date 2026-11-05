[CmdletBinding()]
param(
    [string]$Target = 'unitree@100.121.105.12',
    [string]$IdentityFile,
    [switch]$PrepareOnly
)
$ErrorActionPreference = 'Stop'
if ($Target -notmatch '^[a-zA-Z0-9_.-]+@[a-zA-Z0-9_.-]+$') { throw 'Use user@hostname or user@IPv4' }
$root = Split-Path $PSScriptRoot -Parent
$release = 'go2-direct-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8)
$out = Join-Path $root 'artifacts'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$archive = Join-Path $out "$release.tar.gz"
$stage = Join-Path $out $release
New-Item -ItemType Directory -Path $stage | Out-Null
Copy-Item -LiteralPath (Join-Path $root 'go2_remote') -Destination $stage -Recurse
Copy-Item -LiteralPath (Join-Path $root 'deploy') -Destination $stage -Recurse
$toolDir = Join-Path $stage 'tools'
New-Item -ItemType Directory -Path $toolDir | Out-Null
Copy-Item -LiteralPath (Join-Path $root 'tools/prepare_rgbd_source.py') -Destination $toolDir
# Windows checkouts may contain CRLF. Linux bash requires LF, without a BOM.
$utf8 = New-Object System.Text.UTF8Encoding($false)
Get-ChildItem -LiteralPath (Join-Path $stage 'deploy') -Filter '*.sh' | ForEach-Object {
    $content = [System.IO.File]::ReadAllText($_.FullName).Replace("`r`n", "`n")
    [System.IO.File]::WriteAllText($_.FullName, $content, $utf8)
}
& tar '--exclude=__pycache__' '--exclude=*.pyc' -czf $archive -C $stage go2_remote deploy tools
if ($LASTEXITCODE -ne 0) { throw 'Packaging failed' }
Write-Host "Prepared: $archive"
if ($PrepareOnly) { exit 0 }
$sshOptions = @('-o','ConnectTimeout=8')
if ($IdentityFile) { $sshOptions += @('-i',$IdentityFile,'-o','IdentitiesOnly=yes') }
& scp @sshOptions $archive "${Target}:/home/unitree/$release.tar.gz"
if ($LASTEXITCODE -ne 0) { throw 'Upload failed; active service unchanged' }
$command = "mkdir /home/unitree/$release && tar -xzf /home/unitree/$release.tar.gz -C /home/unitree/$release && sudo bash /home/unitree/$release/deploy/activate-update.sh"
& ssh @sshOptions -t $Target $command
if ($LASTEXITCODE -ne 0) { throw 'Activation failed; inspect the remote output' }
