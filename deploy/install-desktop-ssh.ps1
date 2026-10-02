# This desktop uses Tailscale inside mirrored WSL and OpenSSH on Windows.
# Forward only within the tailnet; leave the viewer and Windows firewall intact.
$ErrorActionPreference = 'Stop'
if ((Get-Service sshd).Status -ne 'Running') { throw 'Start Windows OpenSSH Server first.' }
& wsl.exe -e python3 -c "import socket; s=socket.create_connection(('127.0.0.1',22),3); b=s.recv(256); s.close(); assert b.startswith(b'SSH-'), b; print(b.decode().strip())"
if ($LASTEXITCODE -ne 0) { throw 'WSL cannot reach Windows SSH on localhost:22. Check mirrored networking.' }
& wsl.exe -u root -e tailscale serve --bg --tcp 2222 tcp://127.0.0.1:22
if ($LASTEXITCODE -ne 0) { throw 'Could not configure Tailscale SSH forwarding.' }
& wsl.exe -e tailscale serve status
if ($LASTEXITCODE -ne 0) { throw 'Could not read forwarding status.' }
Write-Host 'Notebook: ssh -p 2222 agono@100.74.225.72 whoami'
Write-Host 'Authentication from the notebook must be checked separately.'
