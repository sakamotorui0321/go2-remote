# Keeps a WSL foreground process alive; usable from the Windows Startup folder.
$ErrorActionPreference = 'Stop'
$mutex = [System.Threading.Mutex]::new($false, 'Local\Go2RemoteDesktop')
if (-not $mutex.WaitOne(0)) { exit 0 }
$root = Split-Path -Parent $PSScriptRoot
$linuxRoot = (& wsl.exe -e wslpath -a $root).Trim()
try {
  while ($true) {
    & wsl.exe -e bash "$linuxRoot/deploy/run-desktop.sh" 'unitree@100.121.105.12' '/home/sakamotorui/.ssh/id_ed25519_go2_desktop'
    Start-Sleep -Seconds 5
  }
} finally {
  $mutex.ReleaseMutex()
  $mutex.Dispose()
}
