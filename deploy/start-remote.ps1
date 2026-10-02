# Run on the notebook. Uses its own SSH credentials, never copies private keys.
[CmdletBinding()]
param(
    [ValidateSet('Start', 'Status')][string]$Action = 'Start',
    [string]$DesktopTarget = 'agono@100.74.225.72',
    [ValidateRange(1,65535)][int]$DesktopPort = 2222,
    [string]$Go2Target = 'unitree@100.121.105.12',
    [string]$ViewerUrl = 'http://100.74.225.72:8091',
    [switch]$PrintCommand
)
$ErrorActionPreference = 'Stop'
foreach ($target in @($DesktopTarget, $Go2Target)) {
    if ($target -notmatch '^[a-zA-Z0-9_.-]+@[a-zA-Z0-9_.:-]+$') { throw 'Use user@hostname or user@IP' }
}
$options = @('-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2')
$go2Command = if ($Action -eq 'Start') {
    'sudo systemctl start go2-remote.service && systemctl is-active go2-remote.service'
} else { 'systemctl is-active go2-remote.service' }
$desktopCommand = if ($Action -eq 'Start') {
    'schtasks.exe /Run /TN Go2RemoteViewer'
} else { 'schtasks.exe /Query /TN Go2RemoteViewer /FO LIST' }
if ($PrintCommand) {
    [pscustomobject]@{ Go2 = @($Go2Target, $go2Command); Desktop = @('-p', $DesktopPort, $DesktopTarget, $desktopCommand); Viewer = $ViewerUrl } | ConvertTo-Json -Depth 3
    exit 0
}
Get-Command ssh -ErrorAction Stop | Out-Null
$failed = $false
Write-Host "Go2: $Go2Target"
$go2Options = @($options)
if ($Action -eq 'Start') { $go2Options += '-t' }
& ssh @go2Options $Go2Target $go2Command
if ($LASTEXITCODE -ne 0) { Write-Warning 'Go2 SSH/service command failed.'; $failed = $true }
# Still start the viewer if Go2 is offline; its existing supervisor waits for Go2.
Write-Host "Desktop: $DesktopTarget"
& ssh @options -p $DesktopPort $DesktopTarget $desktopCommand
if ($LASTEXITCODE -ne 0) { Write-Warning 'Desktop SSH/task command failed.'; $failed = $true }
$ready = $false
$attempts = if ($Action -eq 'Start') { 15 } else { 1 }
for ($i = 0; $i -lt $attempts; $i++) {
    try {
        $config = Invoke-RestMethod -Uri "$($ViewerUrl.TrimEnd('/'))/api/config" -TimeoutSec 2
        if ($config.deployment -eq 'desktop') { $ready = $true; break }
    } catch { }
    if ($i -lt $attempts - 1) { Start-Sleep -Seconds 2 }
}
if (-not $ready) { Write-Warning 'Viewer not ready. Check desktop login, Tailscale and the scheduled task.'; exit 1 }
Write-Host "Viewer ready: $ViewerUrl/"
Write-Host 'Viewer availability does not confirm live camera data. Check the page before operation.'
if ($failed) { exit 1 }
