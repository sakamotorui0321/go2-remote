param([ValidateSet('video','bag')][string]$Kind, [string]$SessionId)
. "$PSScriptRoot/common.ps1"
if (-not $Kind) { $Kind = Read-Host 'Kind (video or bag)' }
if ($Kind -notin @('video','bag')) { throw 'Choose video or bag' }
if (-not $SessionId) { $SessionId = Read-Host 'Session ID shown in the web screen' }
$pattern = if ($Kind -eq 'bag') { '^bag-\d{8}T\d{6}-[a-f0-9]{12}$' } else { '^\d{8}T\d{6}_\d{6}Z_[a-f0-9]{8}$' }
if ($SessionId -notmatch $pattern) { throw 'Invalid session ID' }
$remote = '/home/unitree/go2-recordings/' + $(if ($Kind -eq 'bag') { 'rosbags/' }) + $SessionId
$dest = Join-Path $PSScriptRoot 'downloads'
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Write-Host 'Stop the recording in the browser before copying. The source on Go2 is preserved.'
& scp @sshKey -r "${target}:$remote" $dest
if ($LASTEXITCODE -ne 0) { throw 'Copy failed; files may be partial. Retry after reconnecting.' }
Write-Host "Saved: $dest\$SessionId"
