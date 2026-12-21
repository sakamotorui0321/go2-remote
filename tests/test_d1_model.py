"""Optional offline regression checks against the installed D1 URDF and FCL."""
from pathlib import Path
import math
import unittest
import zipfile
from xml.etree import ElementTree as ET

from go2_remote.arm import joint_positions

ARCHIVE = Path(__file__).resolve().parents[1]/'artifacts/d1-check-20261216/d1_model.zip'


class D1ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ARCHIVE.is_file():
            raise unittest.SkipTest('D1 model unavailable')
        try:
            import numpy as np
            from scipy.spatial.transform import Rotation
            from go2_remote.d1_fold import FoldMeshes
        except ModuleNotFoundError as exc:
            raise unittest.SkipTest(str(exc))
        cls.np,cls.R = np,Rotation
        cls.model=FoldMeshes(ARCHIVE)
        with zipfile.ZipFile(ARCHIVE) as z:
            cls.joints=ET.fromstring(z.read('d1_description/urdf/d1_description.urdf')).findall('joint')

    def verify_frames(self,q,width):
        # Rebuild /joint_states kinematics independently of the FCL code,
        # using the URDF's full axis vector and fixed frame rotations.
        np=self.np
        pos=joint_positions([*q[:6],width])
        self.model.overlap(q,width)
        frames={'base_link':np.eye(4)}
        for j,value in zip(self.joints,pos):
            parent=j.find('parent').get('link')
            child=j.find('child').get('link')
            origin=j.find('origin')
            r=self.R.from_euler('xyz',np.fromstring(origin.get('rpy'),sep=' '))
            axis=np.fromstring(j.find('axis').get('xyz'),sep=' ')
            t=np.fromstring(origin.get('xyz'),sep=' ')
            if j.get('type')=='prismatic':
                t+=r.apply(axis*value)
            else:
                r=r*self.R.from_rotvec(axis*value)
            m=np.eye(4)
            m[:3,:3],m[:3,3]=r.as_matrix(),t
            f=frames[child]=frames[parent]@m
            part=self.model.parts[child]
            np.testing.assert_allclose(part.getRotation(),f[:3,:3],rtol=0,atol=1e-8)
            np.testing.assert_allclose(part.getTranslation(),f[:3,3],rtol=0,atol=1e-8)

    def test_all_link_transforms(self):
        poses=[[134.5,-90.5,20.,87.,15.,13.,-12.],[0,-85,85,0,0,0]]
        for i in range(6):
            for a in (-30.,0.,30.):
                q=[0.]*6
                q[i]=a
                poses.append(q)
        for q in poses:
            for width in (0,30,60):
                self.verify_frames(q,width)

    def test_positive_base_turn_is_clockwise_for_both_planners(self):
        part=self.model.parts['Link1']
        origin=[0.]*6
        self.model.overlap(origin,0)
        base=part.getRotation().copy()
        for angle in (-30.,30.):
            for group in (False,True):
                if group:
                    result=self.model.check_group(origin,[angle,5.,0.,0.,0.,0.])
                else:
                    result=self.model.check(origin,0,angle)
                self.assertEqual(result,'')
                relative=part.getRotation()@base.T
                self.assertAlmostEqual(math.degrees(math.atan2(relative[1,0],relative[0,0])),-angle)

    def test_known_overlap_still_rejected(self):
        pose=[0.,-91.,83.,15.,34.,-17.]
        self.assertIn('重なり',self.model.check(pose,0,.1))
        self.assertIn('重なり',self.model.check_group(pose,[.1,*pose[1:]]))
