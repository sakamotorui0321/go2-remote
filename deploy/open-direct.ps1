# One-window launcher for the laptop. No robot services or controls are changed.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$package = Join-Path $PSScriptRoot '../delivery/Go2-Remote-PC'
. (Join-Path $package 'common.ps1')
$laptopKey = Join-Path $env:USERPROFILE '.ssh/go2_remote_codex_ed25519'
if (!(Test-Path -LiteralPath $keyPath) -and (Test-Path -LiteralPath $laptopKey)) { $keyPath = $laptopKey }
$form = New-Object Windows.Forms.Form
$form.Text = 'Go2 遠隔操作'
$form.Font = New-Object Drawing.Font('Yu Gothic UI',11)
$form.ClientSize = New-Object Drawing.Size(530,180)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
function Add-Row($control, $top, $height) {
    $control.Location = New-Object Drawing.Point(18,$top)
    $control.Size = New-Object Drawing.Size(493,$height)
    $form.Controls.Add($control)
}
$status = New-Object Windows.Forms.Label
$status.Text = 'Go2への接続を確認しています…'
Add-Row $status 15 54
$link = New-Object Windows.Forms.LinkLabel
$link.Enabled = $false
Add-Row $link 72 34
$hint = New-Object Windows.Forms.Label
$hint.Text = 'Go2の電源を入れ、このウィンドウを開いたままお待ちください。'
Add-Row $hint 115 55

$port = [int]$cfg.LocalPort
$used = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
while ($port -in $used) { $port++ }
$url = "http://127.0.0.1:$port/"
$link.Text = '操作画面を開く　' + $url
$link.add_LinkClicked({ if ($link.Enabled) { Start-Process $url } })
$log = Join-Path $env:TEMP "go2-direct-ssh-$PID.log"
$queue = New-Object 'System.Collections.Generic.Queue[string]'
$child = $null
$dns = $null
$wifiRetry = [datetime]::MinValue
$scanStarted = $false
function Request-WifiScan {
    if (-not ('Go2Wlan' -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class Go2Wlan {
    [DllImport("wlanapi.dll")] public static extern int WlanOpenHandle(uint version, IntPtr reserved, out uint actual, out IntPtr handle);
    [DllImport("wlanapi.dll")] public static extern int WlanScan(IntPtr handle, ref Guid id, IntPtr ssid, IntPtr ie, IntPtr reserved);
    [DllImport("wlanapi.dll")] public static extern int WlanCloseHandle(IntPtr handle, IntPtr reserved);
}
"@
    }
    $handle = [IntPtr]::Zero; $version = [uint32]0
    if ([Go2Wlan]::WlanOpenHandle(2,[IntPtr]::Zero,[ref]$version,[ref]$handle) -eq 0) {
        try {
            foreach ($adapter in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
                if ($adapter.NetworkInterfaceType -eq 'Wireless80211') {
                    $guid = [guid]$adapter.Id
                    [void][Go2Wlan]::WlanScan($handle,[ref]$guid,[IntPtr]::Zero,[IntPtr]::Zero,[IntPtr]::Zero)
                }
            }
        } finally { [void][Go2Wlan]::WlanCloseHandle($handle,[IntPtr]::Zero) }
    }
}
$round = 0
$next = [datetime]::MinValue
$started = [datetime]::MinValue
$everReady = $false
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 750
function Stop-Tunnel {
    if ($script:child) {
        if (!$script:child.HasExited) { $script:child.Kill(); $script:child.WaitForExit(2000) | Out-Null }
        $script:child.Dispose()
        $script:child = $null
    }
}
function Fill-Targets {
    $addresses = @()
    if ($script:dns -and $script:dns.Status -eq 'RanToCompletion') {
        $addresses = @($script:dns.Result | ForEach-Object { $_.ToString() })
    }
    foreach ($addr in (@($addresses) + @('192.168.22.11',$cfg.Host) | Select-Object -Unique)) {
        if ($addr) { $queue.Enqueue($addr) }
    }
    $script:dns = [Net.Dns]::GetHostAddressesAsync('ubuntu.local')
}
function Start-Tunnel($address) {
    $script:activeAddress = $address
    $params = $sshBase + @('-o','BatchMode=yes','-o','IdentitiesOnly=yes','-i',$keyPath,
        '-o','ExitOnForwardFailure=yes','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=2',
        '-N','-L',"127.0.0.1:${port}:127.0.0.1:8090",($cfg.User+'@'+$address))
    $quoted = ($params | ForEach-Object { '"' + $_ + '"' }) -join ' '
    $script:child = Start-Process ssh.exe -ArgumentList $quoted -WorkingDirectory $package -WindowStyle Hidden -PassThru -RedirectStandardError $log
    $script:started = Get-Date
    $script:everReady = $false
    $status.Text = "Go2に接続中…　$address"
}
$timer.add_Tick({
    try {
        if ((Get-Date) -lt $script:next) { return }
        if (!(Test-Path -LiteralPath $keyPath)) { throw 'このPCにはGo2用のSSH鍵がありません。Setup-Go2.cmdを一度実行してください。' }
        if ($script:child -and !$script:child.HasExited) {
            $ok = $false
            try {
                $api = Invoke-RestMethod ($url+'api/status') -TimeoutSec 2
                $ok = $api.app -eq 'go2-remote'
            } catch {}
            $link.Enabled = $ok
            if ($ok) {
                # Only offer a D1 session on explicitly configured installations.
                if (!$script:everReady -and $script:activeAddress -match '^[0-9a-zA-Z:.%_-]+$' -and
                    (Test-Path -LiteralPath "$PSScriptRoot/../config.d1.local.json" -PathType Leaf) -and
                    (Test-Path -LiteralPath "$PSScriptRoot/../artifacts/d1-check-20261216/d1_model.zip" -PathType Leaf) -and
                    (Test-Path -LiteralPath "$PSScriptRoot/start-arm.ps1" -PathType Leaf)) {
                    $armArgs = '-NoProfile -ExecutionPolicy Bypass -File "' + $PSScriptRoot + '\start-arm.ps1" -NoBrowser -RobotAddress "' + $script:activeAddress + '"'
                    Start-Process powershell.exe -ArgumentList $armArgs -WindowStyle Hidden -ErrorAction Continue
                }
                $script:everReady = $true
                $status.Text = 'Go2に接続しました。下のリンクをクリックしてください。'
                $hint.Text = '操作中はこのウィンドウを開いたままにしてください。閉じると接続が終了します。'
                $script:next = (Get-Date).AddSeconds(4)
                return
            }
            if ($script:everReady) {
                $status.Text = 'Go2との接続を確認しています…'
                $script:started = Get-Date
                $script:everReady = $false
            }
            if (((Get-Date)-$script:started).TotalSeconds -lt 16) { return }
        }
        $link.Enabled = $false
        if ($script:child) { Stop-Tunnel }
        if ($queue.Count -eq 0) {
            if ($script:round -gt 0 -and (Get-Date) -ge $script:wifiRetry) {

                $ssid = 'TP-Link_FD3A_2_4GHz'
                $current = netsh wlan show interfaces
                if (!$script:scanStarted -and !($current -match "^\s*SSID\s*:\s*$ssid\s*$") -and
                    ((netsh wlan show profiles) -match ":\s*$ssid\s*$")) {
                    Request-WifiScan
                    $script:scanStarted = $true
                    $script:next = (Get-Date).AddSeconds(4)
                    $status.Text = 'TP-LinkのWi-Fiを探しています…'
                    return
                }
                $script:scanStarted = $false
                $script:wifiRetry = (Get-Date).AddSeconds(60)
                if (!( $current -match "^\s*SSID\s*:\s*$ssid\s*$") -and
                    ((netsh wlan show networks) -match "SSID\s+\d+\s*:\s*$ssid\s*$") -and
                    ((netsh wlan show profiles) -match ":\s*$ssid\s*$")) {
                    netsh wlan connect "name=$ssid" | Out-Null
                    $status.Text = "保存済みの $ssid に接続しています…"
                    $script:next = (Get-Date).AddSeconds(5)
                    return
                }
            }
            $script:round++
            Fill-Targets
            $hint.Text = 'Go2の電源とTP-Linkの接続を確認してください。有線直結も自動で探します。'
        }
        Start-Tunnel ($queue.Dequeue())
    } catch {
        $timer.Stop()
        $link.Enabled = $false
        $status.Text = $_.Exception.Message
        $hint.Text = 'このウィンドウを閉じて、もう一度起動してください。'
    }
})
$form.add_Shown({ $script:dns = [Net.Dns]::GetHostAddressesAsync('ubuntu.local'); $timer.Start() })
try { [void]$form.ShowDialog() } finally { $timer.Stop(); Stop-Tunnel; $timer.Dispose(); $form.Dispose() }
