import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch


class StartupGaitTests(unittest.TestCase):
    def run_helper(self, directory, acknowledged=True, receiver=True, moving=False):
        spec=importlib.util.spec_from_file_location('startup_gait',Path(__file__).parents[1]/'deploy/select-static-walk.py')
        module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        clock=[0.]; callbacks={}; requests=[]
        def publish(msg):
            requests.append(msg)
            if acknowledged: callbacks['/api/sport/response'](NS(header=NS(identity=msg.header.identity,status=NS(code=0))))
        def subscribe(typ, topic, callback, qos):
            callbacks[topic]=callback
        def spin(node,timeout_sec):
            clock[0]+=.05
            callbacks['/sportmodestate'](NS(mode=0,error_code=100,body_height=.3,velocity=[.15 if moving else 0,0,0],yaw_speed=0))
        node=NS(create_publisher=lambda *a:NS(publish=publish,get_subscription_count=lambda:int(receiver)),
                create_subscription=subscribe,destroy_node=lambda:None)
        rclpy=NS(init=lambda:None,shutdown=lambda:None,create_node=lambda _:node,spin_once=spin)
        def request(): return NS(header=NS(identity=NS(id=0,api_id=0)),parameter='')
        modules={'rclpy':rclpy,'rclpy.qos':NS(qos_profile_sensor_data=None),
                 'unitree_api.msg':NS(Request=request,Response=object),'unitree_go.msg':NS(SportModeState=object)}
        with patch.dict(sys.modules,modules), patch.object(sys,'argv',['gait','--apply','--once-directory',str(directory)]), \
                patch.object(module.time,'monotonic',lambda:clock[0]), contextlib.redirect_stdout(io.StringIO()):
            module.main()
        return requests

    def test_acknowledged_once_and_no_move_or_posture(self):
        with tempfile.TemporaryDirectory() as path:
            requests=self.run_helper(path)
            self.assertEqual([m.header.identity.api_id for m in requests],[1061])
            self.assertEqual(requests[0].parameter,'{}')
            self.assertTrue((Path(path)/'success').exists())
            self.assertEqual(self.run_helper(path),[])

    def test_no_ack_prevents_repeated_request(self):
        with tempfile.TemporaryDirectory() as path:
            with self.assertRaisesRegex(RuntimeError,'acknowledgement'): self.run_helper(path,False)
            self.assertTrue((Path(path)/'attempted').exists())
            self.assertFalse((Path(path)/'success').exists())
            with self.assertRaisesRegex(RuntimeError,'automatic repeat'): self.run_helper(path)

    def test_absent_command_receiver_never_attempts(self):
        with tempfile.TemporaryDirectory() as path:
            with self.assertRaisesRegex(RuntimeError,'no request sent'): self.run_helper(path,receiver=False)
            self.assertFalse((Path(path)/'attempted').exists())

    def test_moving_robot_never_receives_gait_change(self):
        with tempfile.TemporaryDirectory() as path:
            with self.assertRaisesRegex(RuntimeError,'no request sent'): self.run_helper(path,moving=True)
            self.assertFalse((Path(path)/'attempted').exists())
