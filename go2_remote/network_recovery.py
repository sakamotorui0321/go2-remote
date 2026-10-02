"""Restore only the approved auxiliary sensor address after NM activation."""
import argparse
import json
import os
import subprocess

PRIMARY = '192.168.123.18/24'
AUXILIARY = '192.168.1.2/24'


def repair_needed(addresses, state):
    # Never fight an activating profile or change an unexpected network.
    return (state.split()[0:1] == ['100'] and bool(addresses)
            and addresses[0] == PRIMARY and set(addresses) <= {PRIMARY, AUXILIARY}
            and AUXILIARY not in addresses)


def read_addresses():
    data = json.loads(subprocess.check_output(
        ['ip', '-j', '-4', 'address', 'show', 'dev', 'eth0'], timeout=5))
    return ['%s/%s' % (a['local'], a['prefixlen'])
            for interface in data for a in interface.get('addr_info', [])
            if a.get('family') == 'inet']


def check_and_repair(apply=False):
    state = subprocess.check_output(
        ['nmcli', '-g', 'GENERAL.STATE', 'device', 'show', 'eth0'], timeout=5).decode().strip()
    addresses = read_addresses()
    needed = repair_needed(addresses, state)
    if apply and needed:
        subprocess.run(['ip', 'addr', 'add', AUXILIARY, 'dev', 'eth0'], check=True, timeout=5)
        if AUXILIARY not in read_addresses():
            raise RuntimeError('Auxiliary address did not remain present')
        # Restart the affected sensor only. Viewer/motion/camera stay running.
        subprocess.run(['systemctl', 'try-restart', 'go2-l2.service'], check=True, timeout=20)
        print('Restored auxiliary sensor address; L2 restart requested', flush=True)
    elif not apply:
        print(json.dumps({'addresses': addresses, 'state': state, 'repair_needed': needed}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not args.apply:
        return check_and_repair()
    if os.geteuid() != 0:
        parser.error('--apply requires sudo')
    import fcntl
    with open('/run/go2-remote-network.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return  # Boot recovery is already running; let it finish.
        check_and_repair(apply=True)


if __name__ == '__main__':
    main()
