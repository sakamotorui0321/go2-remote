import unittest
from unittest.mock import patch
from go2_remote.network_recovery import repair_needed, check_and_repair, PRIMARY, AUXILIARY


class NetworkRecoveryTests(unittest.TestCase):
    def test_repair_verifies_address_and_only_restarts_l2(self):
        with patch('go2_remote.network_recovery.subprocess.check_output', return_value=b'100 (connected)'), \
             patch('go2_remote.network_recovery.read_addresses', side_effect=[[PRIMARY], [PRIMARY, AUXILIARY]]), \
             patch('go2_remote.network_recovery.subprocess.run') as run:
            check_and_repair(apply=True)
            self.assertEqual([c.args[0] for c in run.call_args_list],
                             [['ip', 'addr', 'add', AUXILIARY, 'dev', 'eth0'],
                              ['systemctl', 'try-restart', 'go2-l2.service']])

    def test_healthy_network_does_not_restart_anything(self):
        with patch('go2_remote.network_recovery.subprocess.check_output', return_value=b'100 (connected)'), \
             patch('go2_remote.network_recovery.read_addresses', return_value=[PRIMARY, AUXILIARY]), \
             patch('go2_remote.network_recovery.subprocess.run') as run:
            check_and_repair(apply=True)
            run.assert_not_called()

    def test_only_missing_auxiliary_on_stable_expected_network_is_repaired(self):
        self.assertTrue(repair_needed([PRIMARY], '100 (connected)'))
        self.assertFalse(repair_needed([PRIMARY, AUXILIARY], '100 (connected)'))
        for addresses in ([], [AUXILIARY], ['10.0.0.2/24'],
                          [PRIMARY, '10.0.0.2/24'], [AUXILIARY, PRIMARY]):
            self.assertFalse(repair_needed(addresses, '100 (connected)'))
        for state in ('70 (connecting)', '30 (disconnected)', '10 (unmanaged)', ''):
            self.assertFalse(repair_needed([PRIMARY], state))
