"""Read-only D1 mesh checks for a single proposed fold segment. No transport."""
from itertools import combinations
import math
import zipfile
from xml.etree import ElementTree as ET

import fcl
import numpy as np

from .arm import joint_positions


def _rotation(axis, angle):
    m = np.eye(4)
    i, j = (axis+1) % 3, (axis+2) % 3
    m[i, i] = m[j, j] = math.cos(angle)
    m[i, j], m[j, i] = -math.sin(angle), math.sin(angle)
    return m


class FoldMeshes:
    """Use the pinned RViz URDF. Exclude direct parent pairs and opposing pads.

    Samples don't certify clearance, monitor the real arm, or model the Go2.
    The actual J6 aperture is unknown; test three model openings.
    """
    def __init__(self, archive):
        self.parts = {}
        self.geometry = []
        self.chain = []
        with zipfile.ZipFile(archive) as src:
            root = ET.fromstring(src.read('d1_description/urdf/d1_description.urdf'))
            for link in root.findall('link'):
                body = link.find('collision')
                if body.find('origin').attrib != {'xyz':'0 0 0','rpy':'0 0 0'}:
                    raise ValueError('unexpected mesh transform')
                path = body.find('geometry/mesh').get('filename').removeprefix('package://')
                raw = src.read(path)
                n = int.from_bytes(raw[80:84], 'little')
                stl = [('normal','<f4',3), ('v','<f4',9), ('attr','<u2')]
                v = np.frombuffer(raw, dtype=stl, offset=84)['v'].reshape(-1,3).astype(float)
                if not n or len(v) != n*3 or not np.isfinite(v).all():
                    raise ValueError('invalid mesh')
                shape = fcl.BVHModel()
                shape.beginModel(n, n*3)
                shape.addSubModel(v, np.arange(n*3,dtype=np.int32).reshape(-1,3))
                shape.endModel()
                self.geometry.append(shape)
                self.parts[link.get('name')] = fcl.CollisionObject(shape)
        exclude = {frozenset(('Link7_1','Link7_2'))}
        names = ['Joint%d' % i for i in range(1,7)] + ['Joint7_1','Joint7_2']
        if [j.get('name') for j in root.findall('joint')] != names:
            raise ValueError('unexpected D1 joint order')
        for joint in root.findall('joint'):
            parent, child = (joint.find(x).get('link') for x in ('parent','child'))
            exclude.add(frozenset((parent,child)))
            origin = joint.find('origin')
            t = np.eye(4)
            t[:3,3] = np.fromstring(origin.get('xyz'),sep=' ')
            rpy = np.fromstring(origin.get('rpy'),sep=' ')
            for i in (2,1,0):
                t = t @ _rotation(i, rpy[i])
            axis = np.fromstring(joint.find('axis').get('xyz'),sep=' ')
            slide = joint.get('type')=='prismatic'
            if not slide and abs(axis[2]) != 1:
                raise ValueError('unexpected joint axis')
            self.chain.append((parent,child,t,axis,slide))
        if len(self.chain)!=8 or len(self.parts)!=9:
            raise ValueError('unexpected topology')
        self.pairs = [(x,y) for x,y in combinations(self.parts,2) if frozenset((x,y)) not in exclude]

    def overlap(self, angles, width):
        frames = {'base_link':np.eye(4)}
        # Ignore any measured J6 servo angle; the aperture is an independent
        # model input. Exactly the same units and signs as /joint_states.
        positions = joint_positions([*angles[:6], width])
        for (parent,child,t,axis,slide),q in zip(self.chain, positions):
            m = frames[parent] @ t
            if slide:
                m[:3,3] += m[:3,:3] @ (q*axis)
            else:
                m = m @ _rotation(2, q*axis[2])
            frames[child] = m
            self.parts[child].setTransform(fcl.Transform(m[:3,:3],m[:3,3]))
        for x,y in self.pairs:
            if fcl.collide(self.parts[x],self.parts[y],fcl.CollisionRequest(),fcl.CollisionResult()):
                return x,y

    def check(self, start, joint, target):
        q = list(start)
        n = max(1, math.ceil(abs(q[joint]-target)))
        for k in range(n+1):
            q[joint] = start[joint]+(target-start[joint])*k/n
            for width in (0,30,60):
                pair = self.overlap(q,width)
                if pair:
                    where = '現在姿勢' if not k else '途中の姿勢'
                    return f'モデルの{where}で {pair[0]} と {pair[1]} が重なります'
        return ''

    def check_group(self, origin, target):
        # Nominal segment only. Does not model servo lag, the Go2 or nearby objects.
        n=max(1,math.ceil(max(abs(a-b) for a,b in zip(origin,target))/.5))
        for k in range(n+1):
            q=[a+(b-a)*k/n for a,b in zip(origin,target)]
            for width in (0,30,60):
                pair=self.overlap(q,width)
                if pair:
                    where='開始姿勢' if k==0 else '移動経路'
                    return f'モデルの{where}で {pair[0]} と {pair[1]} が重なります'
        return ''
