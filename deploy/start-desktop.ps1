# Keeps a WSL foreground process alive; usable from the Windows Startup folder.
$ErrorActionPreference = 'Stop'
try {
  $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8091/api/config' -TimeoutSec 2
  if ($health.deployment -eq 'desktop') {
    Write-Host 'Go2 viewer is already running: http://127.0.0.1:8091/'
    exit 0
  }
} catch { } # Offline is expected before launch.
$mutex = [System.Threading.Mutex]::new($false, 'Local\Go2RemoteDesktop')
if (-not $mutex.WaitOne(0)) { exit 0 }
$root = Split-Path -Parent $PSScriptRoot
$linuxRoot = (& wsl.exe -e wslpath -a $root).Trim()
if ($LASTEXITCODE -ne 0 -or -not $linuxRoot) { throw 'Cannot access repository from WSL' }
try {
  while ($true) {
    & wsl.exe -e bash "$linuxRoot/deploy/run-desktop.sh" 'unitree@100.121.105.12' '/home/sakamotorui/.ssh/id_ed25519_go2_desktop'
    Start-Sleep -Seconds 5
  }
} finally {
  $mutex.ReleaseMutex()
  $mutex.Dispose()
}
