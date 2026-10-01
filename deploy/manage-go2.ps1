# Run from the desktop or a notebook with Tailscale and SSH.
# Passwords are entered only in SSH's terminal; none are stored by this script.
[CmdletBinding()]
param(
    [ValidateSet('Status', 'Start', 'Restart', 'Recover')]
    [string]$Action = 'Status',
    [string]$Target = 'unitree@100.121.105.12',
    [switch]$UseWsl,
    [string]$IdentityFile,
    [switch]$PrintCommand
)
$ErrorActionPreference = 'Stop'
if ($Target -notmatch '^[a-zA-Z0-9_.-]+@[a-zA-Z0-9_.:-]+$') { throw 'Use user@hostname or user@IP' }
$commands = @{
    Status = 'systemctl --no-pager --full status go2-remote.service go2-remote-network.service tailscaled.service'
    Start = 'sudo systemctl start go2-remote.service && systemctl --no-pager --full status go2-remote.service'
    Restart = 'sudo systemctl restart go2-remote.service && systemctl --no-pager --full status go2-remote.service'
    Recover = 'sudo systemctl restart go2-remote-network.service go2-remote.service && sudo systemctl start go2-l2.service go2-camera.service go2-mjpeg.service go2-map.service && systemctl --no-pager --full status go2-remote.service'
}
$sshArgs = @('-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2')
if ($UseWsl -and -not $IdentityFile) { $IdentityFile = '/home/sakamotorui/.ssh/id_ed25519_go2_desktop' }
if ($IdentityFile) { $sshArgs += @('-i', $IdentityFile, '-o', 'IdentitiesOnly=yes') }
if ($Action -ne 'Status') { $sshArgs += '-t' }
$sshArgs += @($Target, $commands[$Action])
if ($PrintCommand) {
    [pscustomobject]@{ Launcher = $(if ($UseWsl) {'wsl -e ssh'} else {'ssh'}); Arguments = $sshArgs } | ConvertTo-Json -Depth 3
    exit 0
}
if ($UseWsl) { & wsl.exe -e ssh @sshArgs } else { & ssh @sshArgs }
exit $LASTEXITCODE
