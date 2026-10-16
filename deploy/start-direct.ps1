[CmdletBinding()]
param(
    [string]$Target = 'unitree@100.121.105.12',
    [ValidateRange(1024,65535)][int]$LocalPort = 8090,
    [string]$IdentityFile,
    [switch]$PrintCommand
)
$ErrorActionPreference = 'Stop'
if ($Target -notmatch '^[a-zA-Z0-9_.-]+@[a-zA-Z0-9_.-]+$') { throw 'Use user@hostname or user@IPv4' }
$sshArgs = @('-N', '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2', '-L', "127.0.0.1:${LocalPort}:127.0.0.1:8090")
if ($IdentityFile) { $sshArgs += @('-i', $IdentityFile, '-o', 'IdentitiesOnly=yes') }
$sshArgs += $Target
if ($PrintCommand) { $sshArgs | ConvertTo-Json; exit 0 }
Write-Host "After SSH connects, open http://127.0.0.1:$LocalPort/ . Keep this terminal open; Ctrl+C disconnects."
Write-Host 'Direct laptop -> Go2 connection. Existing Go2 service must already be running.'
& ssh @sshArgs
exit $LASTEXITCODE
