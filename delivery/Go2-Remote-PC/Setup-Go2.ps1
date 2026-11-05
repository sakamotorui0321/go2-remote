param([string]$RobotAddress,[string]$IdentityFile)
. "$PSScriptRoot/common.ps1"
if ($RobotAddress) { $target = $cfg.User + '@' + $RobotAddress }
if ($IdentityFile) {
    $keyPath = $IdentityFile
    $sshKey = $sshBase + @('-i',$keyPath,'-o','IdentitiesOnly=yes')
}
New-Item -ItemType Directory -Force -Path (Split-Path $keyPath) | Out-Null
if (-not (Test-Path -LiteralPath $keyPath)) {
    Write-Host 'Create a NEW key for this PC. Choose a passphrase, or press Enter for none.'
    & ssh-keygen -t ed25519 -f $keyPath -C "go2-$env:COMPUTERNAME"
    if ($LASTEXITCODE -ne 0) { throw 'Key creation failed' }
}
if (-not (Test-Path -LiteralPath "$keyPath.pub")) { throw 'Public key missing; do not overwrite your private key.' }
Write-Host "Public key: $keyPath.pub"
Write-Host 'Next: enter the Ubuntu unitree login password (not the Wi-Fi password).'
$publicKey = (Get-Content -LiteralPath "$keyPath.pub" -Raw).Trim()
if ($publicKey -notmatch '^ssh-ed25519 [A-Za-z0-9+/=]+(?: .*)?$') { throw 'Invalid public key' }
$keyBase64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($publicKey))
$registration = @'
set -e
umask 077
mkdir -p ~/.ssh
chmod 700 ~/.ssh
touch ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
key=$(printf %s PUBLIC_KEY_BASE64 | base64 -d)
grep -qxF "$key" ~/.ssh/authorized_keys || printf '%s\n' "$key" >> ~/.ssh/authorized_keys
'@
$registration = $registration.Replace('PUBLIC_KEY_BASE64',$keyBase64).Replace("`r`n","`n")
$encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($registration))
# Encode the public-key registration script to avoid Windows PowerShell 5.1
# removing embedded shell quotes. This contains no secret key or password.
$remoteCommand = "printf %s $encoded | base64 -d | sh"
& ssh @sshBase -o PubkeyAuthentication=no -o PreferredAuthentications=password $target $remoteCommand
if ($LASTEXITCODE -ne 0) { throw 'Registration failed. Ask the robot owner to register the .pub file; never send the private key.' }
& ssh @sshKey -o PreferredAuthentications=publickey $target 'printf "SSH key OK\n"; hostname'
if ($LASTEXITCODE -ne 0) { throw 'Key login failed' }
Write-Host 'Setup complete. If the key has a passphrase, load it into ssh-agent before starting.'
