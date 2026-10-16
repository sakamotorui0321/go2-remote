[CmdletBinding()]
param(
    [string]$IdentityFile = "$env:USERPROFILE/.ssh/go2_remote_codex_ed25519"
)

$ErrorActionPreference = 'Stop'
Get-Command ssh -ErrorAction Stop | Out-Null
if (-not (Test-Path -LiteralPath $IdentityFile)) {
    throw "SSH identity file not found: $IdentityFile"
}

# Tailscale keeps this address stable when the Wi-Fi DHCP address changes.
$sshArgs = @(
    '-tt',
    '-o', 'BatchMode=yes',
    '-o', 'StrictHostKeyChecking=yes',
    '-o', 'ConnectTimeout=8',
    '-o', 'ServerAliveInterval=10',
    '-o', 'ServerAliveCountMax=3',
    '-o', 'IdentitiesOnly=yes',
    '-i', $IdentityFile,
    'unitree@100.121.105.12'
)

Write-Host 'Go2 SSH reconnect enabled. Press Ctrl+C to stop this script.'
while ($true) {
    Write-Host "[$(Get-Date -Format 'HH:mm:ss')] Connecting to Go2..."
    & ssh @sshArgs
    Write-Host "[$(Get-Date -Format 'HH:mm:ss')] SSH ended (exit $LASTEXITCODE). Retrying in 5 seconds..."
    Start-Sleep -Seconds 5
}
