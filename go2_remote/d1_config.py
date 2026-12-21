"""Local D1 configuration shared by the WSL viewer and Windows probes."""
import ipaddress
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
# Device-side addresses on the dedicated Unitree bus.
WIRED = '192.168.123.18'
ARM = '192.168.123.100'


def load_settings(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        data = {}
    if not isinstance(data, dict) or any(not isinstance(v, str) for v in data.values()):
        raise ValueError('Expected D1 settings as a JSON object of strings')
    overlay = data.get('overlay_ipv4', '')
    if overlay and ipaddress.IPv4Address(overlay) not in ipaddress.IPv4Network('100.64.0.0/10'):
        raise ValueError('Invalid overlay_ipv4')
    pin = data.get('d1_hosts_sha256', '')
    if pin and not re.fullmatch('[0-9a-fA-F]{64}', pin):
        raise ValueError('Invalid d1_hosts_sha256')
    key = data.get('key_name', 'go2_d1_ed25519')
    if not re.fullmatch('[a-zA-Z0-9_-][a-zA-Z0-9_.-]*', key):
        raise ValueError('Invalid key_name')
    return overlay, pin.lower(), key


OVERLAY, HOSTS_PIN, KEY_NAME = load_settings(ROOT / 'config.d1.local.json')
KNOWN_TARGETS = (WIRED, OVERLAY) if OVERLAY else (WIRED,)
HOST_ALIAS = OVERLAY or WIRED
