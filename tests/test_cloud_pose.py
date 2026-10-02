import math
import unittest
from go2_remote.cloud_pose import PoseHistory


class PoseTests(unittest.TestCase):
    def test_sport_pose_frame_and_wxyz_conversion(self):
        poses=PoseHistory(frame='sport_odom')
        wxyz=[math.sqrt(.5),0,0,math.sqrt(.5)]
        q=wxyz[1:]+wxyz[:1]
        poses.add(1,1,[.2,0,.32],q); poses.add(1.01,1.01,[.2,0,.32],q)
        pose=poses.at(1.005)
        self.assertEqual(pose['frame'],'sport_odom')
        self.assertAlmostEqual(pose['quaternion'][2],math.sqrt(.5))
    def test_different_source_clock_and_quaternion_sign(self):
        poses = PoseHistory()
        poses.add(10, -3300, [1,0,0], [0,0,0,1])
        poses.add(10.02, -3299.98, [1.02,0,0], [0,0,0,-1])
        p = poses.at(10.01)
        self.assertAlmostEqual(p['xyz'][0],1.01)
        self.assertEqual(p['quaternion'],[0,0,0,1])
        self.assertIsNone(poses.at(10.03))
        self.assertIsNone(poses.at(9))

    def test_gaps_resets_and_position_jumps_change_session(self):
        for received,stamp,xyz in [(16,7,[0,0,0]),(10.02,0,[0,0,0]),(10.02,2,[2,0,0])]:
            poses = PoseHistory()
            poses.add(10,1,[0,0,0],[0,0,0,1]); session=poses.session
            poses.add(received,stamp,xyz,[0,0,0,1])
            self.assertNotEqual(session,poses.session)
            self.assertIsNone(poses.at(received))

    def test_no_interpolation_across_missing_data(self):
        poses=PoseHistory()
        poses.add(1,1,[0,0,0],[0,0,0,1]); poses.add(1.2,1.2,[0,0,0],[0,0,0,1])
        self.assertIsNone(poses.at(1.1))
        with self.assertRaises(ValueError): poses.add(2,2,[math.nan,0,0],[0,0,0,1])

    def test_short_receive_outage_does_not_erase_a_consistent_map(self):
        poses=PoseHistory()
        poses.add(10,1,[0,0,0],[0,0,0,1]); session=poses.session
        poses.add(11,2,[.1,0,0],[0,0,0,1])
        self.assertEqual(session,poses.session)
        self.assertIsNone(poses.at(10.5))
        poses.add(11.01,2.01,[.1,0,0],[0,0,0,1])
        self.assertIsNotNone(poses.at(11.005))
