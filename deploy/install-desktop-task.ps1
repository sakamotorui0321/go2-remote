# Run once on the desktop as the Windows user who owns the WSL environment.
$ErrorActionPreference = 'Stop'
$name = 'Go2RemoteViewer'
$script = Join-Path $PSScriptRoot 'start-desktop.ps1'
if (-not (Test-Path -LiteralPath $script)) { throw 'start-desktop.ps1 is missing' }
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if ($existing) {
    if ($existing.Actions.Arguments -ne $action.Arguments) {
        throw "Task $name already exists with a different launcher. Inspect it before replacing."
    }
    Write-Host "Task already registered: $name"
} else {
    Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -Settings $settings -Description 'Go2 viewer: remote on-demand launch in the signed-in Windows user session' | Out-Null
    Write-Host "Registered task: $name (user: $user)"
}
Write-Host 'Keep this Windows user signed in. Locking the desktop is OK; sleep/power-off is not.'
