# Install the direct launcher for the current Windows user.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$package = Join-Path $root 'delivery/Go2-Remote-PC'
. (Join-Path $package 'common.ps1')
Get-Command ssh-keygen.exe -ErrorAction Stop | Out-Null
Write-Host 'Go2の電源を入れ、PCをGo2と同じネットワークにつないでください。接続先を確認します…'
$addresses = @()
try { $addresses = @([Net.Dns]::GetHostAddresses('ubuntu.local') | ForEach-Object { $_.ToString() }) } catch {}
$laptopKey = Join-Path $env:USERPROFILE '.ssh/go2_remote_codex_ed25519'
if (!(Test-Path -LiteralPath $keyPath) -and (Test-Path -LiteralPath $laptopKey)) { $keyPath = $laptopKey }
$found = $false
$probeLog = [IO.Path]::GetTempFileName()
try {
    foreach ($address in (@($addresses) + @('192.168.22.11',$cfg.Host) | Select-Object -Unique)) {
        $target = $cfg.User + '@' + $address
        $identity = @('-o','IdentitiesOnly=yes')
        if (Test-Path -LiteralPath $keyPath) { $identity += @('-i',$keyPath) }
        else { $identity += @('-o','PubkeyAuthentication=no') }
        # OpenSSH logs to file so Windows PowerShell 5.1 does not turn stderr into a terminating error.
        [IO.File]::WriteAllText($probeLog,'')
        & ssh.exe -E $probeLog @sshBase @identity -o BatchMode=yes $target 'true'
        if ($LASTEXITCODE -eq 0) { $found = $true; break }
        if ((Get-Content -Raw -LiteralPath $probeLog) -match 'Permission denied') {
            # Authentication was reached after strict verification of the pinned Go2 host key.
            Write-Host 'このPCの公開鍵をGo2に登録します。Go2のunitreeユーザーのパスワードを入力してください。'
            & (Join-Path $package 'Setup-Go2.ps1') -RobotAddress $address -IdentityFile $keyPath
            $found = $true
            break
        }
    }
} finally { Remove-Item -LiteralPath $probeLog }
if (!$found) { throw 'Go2に接続できません。Go2の電源とWi-Fi（TP-Link）または有線接続を確認し、Setup-Go2.cmdをもう一度実行してください。' }
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desktop 'Go2 遠隔操作.lnk'))
$shortcut.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$shortcut.Arguments = '-NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $root 'deploy/open-direct.ps1') + '"'
$shortcut.WorkingDirectory = $root
$shortcut.Description = 'Go2の操作画面に接続'
$shortcut.Save()
Write-Host '設定完了。次回からデスクトップの「Go2 遠隔操作」をダブルクリックしてください。'
