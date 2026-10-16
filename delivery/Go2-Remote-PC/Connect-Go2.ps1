param([switch]$NoBrowser,[switch]$PrintPlan)
. "$PSScriptRoot/common.ps1"
$url = "http://127.0.0.1:$($cfg.LocalPort)/"
$argsList = $sshKey + @('-N','-o','BatchMode=yes','-o','ExitOnForwardFailure=yes','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3','-L',"127.0.0.1:$($cfg.LocalPort):127.0.0.1:8090",$target)
if ($PrintPlan) { [pscustomobject]@{URL=$url;Target=$target;Arguments=$argsList} | ConvertTo-Json -Depth 3; exit 0 }
if (-not (Test-Path -LiteralPath $keyPath)) { throw 'Run 01-Setup.cmd first.' }
if (Get-NetTCPConnection -State Listen -LocalPort $cfg.LocalPort -ErrorAction SilentlyContinue) { throw 'Local port is in use. Close the other launcher or change LocalPort in config.json.' }
$logDir = Join-Path $env:LOCALAPPDATA 'Go2RemotePC'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir ('ssh-' + $PID + '.log')
# Start-Process joins ArgumentList on Windows: quote each value explicitly.
foreach ($arg in $argsList) { if ($arg.Contains('"')) { throw 'Quotes in paths are unsupported' } }
$quoted = ($argsList | ForEach-Object { '"' + $_ + '"' }) -join ' '
$opened = $false
Write-Host "Go2 screen: $url"
Write-Host 'Keep this window open. Ctrl+C stops the connection. Recording continues on Go2.'
Write-Host "SSH diagnostics: $log"
try {
    while ($true) {
        $child = Start-Process -FilePath (Get-Command ssh).Source -ArgumentList $quoted -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -RedirectStandardError $log
        $ready = $false
        while (-not $child.HasExited) {
            try {
                $status = Invoke-RestMethod -Uri ($url + 'api/status') -TimeoutSec 2
                if ($status.app -eq 'go2-remote' -and -not $ready) {
                    Write-Host 'CONNECTED. Refresh the browser if reconnecting.'
                    $ready = $true
                    if (-not $opened -and -not $NoBrowser) { Start-Process $url; $opened = $true }
                }
            } catch { $ready = $false }
            Start-Sleep -Seconds 2
            $child.Refresh()
        }
        $detail = Get-Content -LiteralPath $log -Raw -ErrorAction SilentlyContinue
        if ($detail -match 'Permission denied|Host key verification failed|REMOTE HOST IDENTIFICATION HAS CHANGED|Address already in use') {
            throw "SSH setup needs attention: $detail"
        }
        Write-Host 'Disconnected or robot starting. Retrying in 5 seconds...'
        Start-Sleep -Seconds 5
    }
} finally {
    if ($child -and -not $child.HasExited) { Stop-Process -Id $child.Id -ErrorAction SilentlyContinue }
}
