"""Local-only checks for the Windows and WSL D1 configuration contract."""
import json
from pathlib import Path
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from go2_remote.d1_config import ROOT, load_settings


class D1ConfigTests(unittest.TestCase):
    def test_offline_does_not_require_settings(self):
        with tempfile.TemporaryDirectory() as d:
            options = load_settings(Path(d) / 'missing.json')
        self.assertEqual(options, load_settings(ROOT / 'config.d1.example.json'))
        self.assertEqual(options[:2], ('', ''))

    def test_invalid_options_cannot_select_a_target_or_key(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'settings.json'
            for obj in ([], {'key_name': '../other'}, {'overlay_ipv4': 'localhost'},
                        {'overlay_ipv4': '192.0.2.1'}, {'d1_hosts_sha256': 'short'},
                        {'key_name': 1}, {'key_name': 'key\n'}):
                with self.subTest(obj=obj):
                    path.write_text(json.dumps(obj), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        load_settings(path)

    def test_settings_read_with_windows_encoding(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'settings.json'
            data = dict(overlay_ipv4='100.64.0.1', d1_hosts_sha256='A' * 64, key_name='sample-key')
            path.write_text(json.dumps(data), encoding='utf-8-sig')
            self.assertEqual(load_settings(path), ('100.64.0.1', 'a' * 64, 'sample-key'))

    def test_identity_requires_independent_pin_before_ssh(self):
        with patch.dict(sys.modules, paramiko=types.ModuleType('paramiko')):
            module = runpy.run_path(str(ROOT / 'deploy/d1-identity.py'))
        compile(module['PROBE'], 'D1 probe', 'exec')
        with patch.dict(module['identify'].__globals__, PIN=''):
            with self.assertRaisesRegex(ValueError, 'host key'):
                module['identify'](None)
