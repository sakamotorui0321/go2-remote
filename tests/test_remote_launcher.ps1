# No SSH, robot commands or network traffic: child processes mock both endpoints.
$ErrorActionPreference = 'Stop'
$launcher = (Resolve-Path (Join-Path $PSScriptRoot '../deploy/start-remote.ps1')).Path.Replace("'", "''")
foreach ($case in @(
    @{Name='ready'; Go2=0; Desktop=0; Ready=$true; Expected=0},
    @{Name='go2-offline'; Go2=255; Desktop=0; Ready=$true; Expected=1},
    @{Name='desktop-denied'; Go2=0; Desktop=255; Ready=$true; Expected=1},
    @{Name='viewer-offline'; Go2=0; Desktop=0; Ready=$false; Expected=1}
)) {
    $body = @'
function global:ssh {
    if ($args -contains 'unitree@100.121.105.12') { $global:LASTEXITCODE = GO2_CODE }
    elseif ($args -contains 'agono@100.74.225.72') {
        if (($args -notcontains '-p') -or ($args -notcontains 2222)) { throw 'Desktop SSH must use port 2222' }
        Write-Output 'DESKTOP_ATTEMPTED'; $global:LASTEXITCODE = DESKTOP_CODE
    }
    else { throw 'Unexpected target' }
}
function global:Invoke-RestMethod { HEALTH_RESULT }
& 'LAUNCHER_PATH' -Action ACTION_NAME
'@
    $health = if ($case.Ready) { "[pscustomobject]@{deployment='desktop'}" } else { "throw 'offline'" }
    $action = if ($case.Ready) { 'Start' } else { 'Status' }
    $body = $body.Replace('GO2_CODE', [string]$case.Go2).Replace('DESKTOP_CODE', [string]$case.Desktop).Replace('HEALTH_RESULT', $health).Replace('LAUNCHER_PATH', $launcher).Replace('ACTION_NAME', $action)
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($body))
    $output = & powershell.exe -NoProfile -EncodedCommand $encoded 2>&1
    if ($LASTEXITCODE -ne $case.Expected) { throw "$($case.Name): unexpected exit code $LASTEXITCODE" }
    if (($output -join "`n") -notmatch 'DESKTOP_ATTEMPTED') { throw "$($case.Name): desktop was skipped" }
    Write-Host "PASS $($case.Name)"
}
