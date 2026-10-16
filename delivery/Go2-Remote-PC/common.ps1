$ErrorActionPreference = 'Stop'
# A relative known-hosts path avoids OpenSSH option parsing of spaces in Windows paths.
Set-Location -LiteralPath $PSScriptRoot
$cfg = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'config.json') -Raw | ConvertFrom-Json
if ($cfg.Host -notmatch '^[a-zA-Z0-9][a-zA-Z0-9.-]*$' -or $cfg.User -notmatch '^[a-zA-Z0-9_][a-zA-Z0-9_-]*$') { throw 'Invalid Host/User in config.json' }
if ($cfg.LocalPort -lt 1024 -or $cfg.LocalPort -gt 65535) { throw 'Invalid LocalPort' }
if ($cfg.KeyName -notmatch '^[a-zA-Z0-9_-]+$') { throw 'Invalid KeyName' }
$keyPath = Join-Path $env:USERPROFILE ('.ssh/' + $cfg.KeyName)
$knownHosts = Join-Path $PSScriptRoot 'robot_known_hosts'
$target = '{0}@{1}' -f $cfg.User,$cfg.Host
$sshBase = @('-o','ConnectTimeout=8','-o','StrictHostKeyChecking=yes','-o','HostKeyAlias=go2-robot','-o','UserKnownHostsFile=robot_known_hosts')
$sshKey = $sshBase + @('-i',$keyPath,'-o','IdentitiesOnly=yes')
Get-Command ssh -ErrorAction Stop | Out-Null
