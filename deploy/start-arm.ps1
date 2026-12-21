param([string]$RobotAddress='192.168.123.18',[switch]$NoBrowser,[switch]$Offline,[switch]$Cable,[string]$VerifiedJ6Angle,[switch]$ObserveOnly,[switch]$WiFi)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath (Split-Path $PSScriptRoot)
$port=8096
$hold=$null
$settings=$null
$wired='192.168.123.18'
if (!$Offline) {
    $settings=Get-Content -LiteralPath './config.d1.local.json' -Encoding UTF8 -Raw | ConvertFrom-Json
    if ($settings.d1_hosts_sha256 -isnot [string] -or $settings.d1_hosts_sha256 -notmatch '^[0-9a-f]{64}$') {
        throw 'Set the verified host file digest in config.d1.local.json. See docs/d1-local.md.'
    }
    if ($settings.overlay_ipv4 -and ($settings.overlay_ipv4 -isnot [string] -or
            $settings.overlay_ipv4 -notmatch '^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.(0|[1-9]\d{0,2})\.(0|[1-9]\d{0,2})$' -or
            ![Net.IPAddress]::TryParse($settings.overlay_ipv4,[ref]$null))) {
        throw 'Invalid overlay_ipv4'
    }
    if ($settings.key_name -isnot [string] -or $settings.key_name -notmatch '^[a-zA-Z0-9_-][a-zA-Z0-9_.-]*$') { throw 'Invalid key_name' }
}
if ($WiFi) {
    if ($Offline -or !$settings.overlay_ipv4) { throw 'WiFi requires overlay_ipv4 in config.d1.local.json' }
    $RobotAddress=$settings.overlay_ipv4
}
if ($ObserveOnly -and ($Offline -or $VerifiedJ6Angle -or $RobotAddress -notin $wired,$settings.overlay_ipv4)) {
    throw 'Observation requires a known online target and no hold angle.'
}
if ($VerifiedJ6Angle) {
    if ($Offline -or $VerifiedJ6Angle -notmatch '^-?[0-9]{1,2}(\.[0-9])?$') {throw 'Invalid verified J6 angle'}
    $hold=[double]::Parse($VerifiedJ6Angle,[Globalization.CultureInfo]::InvariantCulture)
    if ($hold -lt -20 -or $hold -gt 50) {throw 'Invalid verified J6 angle'}
}
if ($RobotAddress -notmatch '^[0-9a-zA-Z:.%_-]+$') { throw 'Invalid address' }
# Reuse only the same release, target and connection mode. Never run
# two online bridges, nor fall back to a live session for an offline launch.
$build='20261217-v4'
$existing=$null
$available=$null
$occupied=$false
foreach ($candidate in 8096,8097) {
    try {
        $session=Invoke-RestMethod "http://127.0.0.1:$candidate/api/arm" -TimeoutSec 2
    } catch {
        if (!$available) { $available=$candidate }
        continue
    }
    if ($session.runtime.build -eq $build -and $session.runtime.revision -eq 12 -and
        $session.runtime.observe_only -is [bool] -and $session.runtime.observe_only -eq [bool]$ObserveOnly -and
        (($null -eq $hold -and $null -eq $session.runtime.sync_hold) -or
         ($null -ne $hold -and $null -ne $session.runtime.sync_hold -and $hold -eq $session.runtime.sync_hold)) -and
        $session.runtime.offline -is [bool] -and
        $session.runtime.offline -eq [bool]$Offline -and
        ($Offline -or $session.runtime.target -eq $RobotAddress)) {
        $port=$candidate
        $existing=$session
        break
    }
    if (!$session.runtime.offline) { $occupied=$true }
}
if (!$existing) {
    if (!$available -or (!$Offline -and $occupied)) {
        throw 'A different D1 viewer is running. Stop it from its original console before starting this version.'
    }
    $port=$available
}
$url="http://127.0.0.1:$port/arm"
$reuse = $existing -and $existing.mode
if ($reuse -and ($Offline -or $existing.fresh -or ($NoBrowser -and !$Cable))) {
    if (!$NoBrowser) { Start-Process $url }
    exit 0
}

# Only on the dedicated, previously identified Go2 USB cable, with no assigned IPv4.
if (!$Offline -and $RobotAddress -eq $wired -and (!$NoBrowser -or $Cable) -and $settings.cable_adapter) {
    $description=$settings.cable_adapter
    $temporary=$settings.temporary_ipv4
    if ($description -isnot [string] -or $temporary -isnot [string] -or
            $temporary -notmatch '^192\.168\.123\.([1-9]|[1-9][0-9]|1[0-9]{2}|2[0-4][0-9]|25[0-4])$' -or
            $temporary -in $wired,'192.168.123.100') { throw 'Invalid cable configuration' }
    $nic=Get-NetAdapter | Where-Object { $_.InterfaceDescription -eq $description -and $_.Status -eq 'Up' }
    if ($nic -and @($nic).Count -eq 1 -and !(Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex $nic.ifIndex -ErrorAction SilentlyContinue | Where-Object IPAddress -NotLike '169.254.*')) {
        $task = {
            param($owner,$index,$viewerPort,$encodedDescription,$temporary)
            $description=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encodedDescription))
            $ErrorActionPreference='Stop'
            $nic=Get-NetAdapter -InterfaceIndex $index
            if ($nic.InterfaceDescription -ne $description -or $nic.Status -ne 'Up') {exit 1}
            $dhcp=(Get-NetIPInterface -InterfaceIndex $index -AddressFamily IPv4).Dhcp
            if ($dhcp -notin 'Enabled','Disabled') {exit 1}
            $ips=@(Get-NetIPAddress -InterfaceIndex $index -AddressFamily IPv4 -ErrorAction SilentlyContinue)
            if ($ips | Where-Object { $_.IPAddress -notlike '169.254.*' -or $_.PrefixOrigin -ne 'WellKnown' }) {exit 1}
            if ($dhcp -eq 'Disabled' -and (!$ips.Count -or (Get-NetIPAddress -InterfaceIndex $index -AddressFamily IPv4 -PolicyStore PersistentStore -ErrorAction SilentlyContinue))) {exit 1}
            if (Get-NetRoute -DestinationPrefix '192.168.123.0/24' -ErrorAction SilentlyContinue) {exit 1}
            if ($owner) { $p=Get-Process -Id $owner }
            New-NetIPAddress -IPAddress $temporary -InterfaceIndex $index -PrefixLength 24 -PolicyStore ActiveStore | Out-Null
            try {
                if ($owner) {
                    $p.WaitForExit()
                } else {
                    # The viewer was already running while the cable was offline.
                    $misses=0
                    while ($misses -lt 3) {
                        Start-Sleep -Seconds 3
                        try {
                            $health=Invoke-RestMethod "http://127.0.0.1:$viewerPort/api/status" -TimeoutSec 2
                            if ($health.app -ne 'go2-remote') { break }
                            $misses=0
                        } catch { $misses++ }
                    }
                }
            } finally {
                if ((Get-NetAdapter -InterfaceIndex $index).InterfaceGuid -eq $nic.InterfaceGuid) {
                    Remove-NetIPAddress -InterfaceIndex $index -IPAddress $temporary -PolicyStore ActiveStore -Confirm:$false -ErrorAction SilentlyContinue
                    if ($dhcp -eq 'Enabled') {
                        Set-NetIPInterface -InterfaceIndex $index -AddressFamily IPv4 -Dhcp Enabled -PolicyStore ActiveStore
                    }
                }
            }
        }
        $ownerPid=if ($reuse) { 0 } else { $PID }
        $encodedDescription=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($description))
        $body="& { $task } $ownerPid $($nic.ifIndex) $port '$encodedDescription' '$temporary'"
        $encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($body))
        try {
            Start-Process powershell.exe -Verb RunAs -WindowStyle Hidden -ArgumentList "-NoProfile -EncodedCommand $encoded"
        } catch {
            Write-Warning 'Cable setup cancelled. You can still use RViz lessons.'
        }
    }
}
if ($reuse) { if (!$NoBrowser) { Start-Process $url }; exit 0 }
$wslArgs=@('-d','Ubuntu-24.04','--','bash','deploy/run-arm.sh','--port',"$port")
if (!$Offline) {
    if ($ObserveOnly) { $wslArgs+='--observe-only' }
    if ($null -ne $hold) { $wslArgs+=@('--verified-j6-angle',$VerifiedJ6Angle) }
    $key=Join-Path (Join-Path $HOME '.ssh') $settings.key_name
    if (!(Test-Path $key)) {throw 'Missing robot SSH key. Use -Offline for lessons.'}
    $wslArgs+=@('--target',$RobotAddress,'--key',$key.Replace('\','/'))
}
Write-Host "D1 RViz2: $url  (jog locked by default, Ctrl+C to close viewer)"
if (!$NoBrowser) {
    $open='for($i=0;$i -lt 60;$i++){try{$s=Invoke-RestMethod http://127.0.0.1:8096/api/arm -TimeoutSec 1;if($s.runtime.build -eq "20261217-v4" -and $s.runtime.offline -eq OFFLINE_MODE -and ($s.ready -or ($i -ge 10 -and $s.view_wait))){Start-Process http://127.0.0.1:8096/arm;break}}catch{};Start-Sleep 1}'
    $mode=if ($Offline) { '$true' } else { '$false' }
    $open=$open.Replace('8096',"$port").Replace('OFFLINE_MODE',$mode)
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList ('-NoProfile -EncodedCommand '+[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($open)))
}
& wsl.exe @wslArgs
exit $LASTEXITCODE
