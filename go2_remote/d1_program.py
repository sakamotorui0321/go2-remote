"""Offline D1 programme planner. Angles are in physical J0..5 degrees.

No transport, no motor state changes. A live caller must supply FoldMeshes and
recheck each transition from fresh measurements. None is for rehearsal only.
The model excludes the Go2, payloads, nearby objects and cable movement.
"""
from itertools import product
import math

from .arm import joint_positions
from .d1_jog import LIMITS, SYNC_RANGES
from .d1_local import LocalPlan, correction, inward_targets, WRIST_ENTRY


# D1 model pinned by arm_rviz. Fixed xyz (mm), rpy (rad), local axis z.
# Carry only the world Z row of each transform so rehearsal needs no FCL.
_JOINTS = (
    ((0, 0, 53.3), (0, 0, -3.1416), 1),
    ((0, 28, 56.3), (1.5708, 0, -3.1416), -1),
    ((0, 269.3, .9), (0, 0, 0), -1),
    ((57.7, 42, -27.5), (-1.5708, 0, -1.5708), 1),
    ((-.1, -23.7, 140.18), (1.5708, -1.5708, 0), -1),
    ((82.5, -1.0782, -23.822), (-1.5708, 0, -1.5708), -1),
    ((-5.6012, -29.636, 70.6), (-1.5714, -1.5708, 0), -1),
    ((-5.6388, 29.64, 70.6), (1.5702, -1.5708, 0), 1),
)
# Conservative local bounds for Link5, Link6 and both fingers, in mm.
_BOXES = (
    ((-4, 87), (-21, 38), (-53, 3)),
    ((-38, 19), (-67, 67), (-1, 77)),
    ((-8, 56), (-8, 20), (-1, 22)),
    ((-8, 56), (-20, 8), (-1, 22)),
)
# Planning margins from the D1 mounting plane, not manufacturer limits.
# The base mesh ends at 57.8 mm and Link1 at 122.6 mm. Avoid sweeping
# a low hand around the base; reject a steeply downward tool at any height.
_MIN_HEIGHT = 65.
_SWEEP_HEIGHT = 130.
_MIN_DIRECTION = -.5  # 30 degrees below horizontal


def _turn(row, axis, angle):
    if angle == 0:
        return row
    c, s = math.cos(angle), math.sin(angle)
    i, j = (axis+1) % 3, (axis+2) % 3
    out = list(row)
    out[i], out[j] = row[i]*c+row[j]*s, row[j]*c-row[i]*s
    return out


def _tool(q):
    """Lowest hand box corner, tool axis Z and distal finger heights."""
    row, z = [0., 0., 1.], 0.
    low = math.inf
    tips = []
    positions = joint_positions([*q[:6], 60.])
    for i, (offset, rpy, sign) in enumerate(_JOINTS):
        height = z + sum(v*d for v, d in zip(row, offset))
        basis = row
        for axis in (2, 1, 0):
            basis = _turn(basis, axis, rpy[axis])
        if i < 6:
            row = basis = _turn(basis, 2, sign*positions[i])
            z = height
        else:
            # Both fingers are children of Link6. Height is affine in the
            # model opening. Its minimum is at 0 or 60 mm, independent of J6.
            travel = basis[2]*sign*positions[i]*1000
            # Centres of the two distal pad faces, closed and fully open.
            tip = height + 55*basis[0] + (6 if i == 6 else -6)*basis[1] + 17*basis[2]
            tips.extend((tip, tip+travel))
            height += min(0., travel)
        if i >= 4:
            low = min(low, height + sum(min(a*v, b*v)
                                         for (a, b), v in zip(_BOXES[i-4], basis)))
    return low, row[2], tips


def _segment(start, end, meshes, straighten=False, entry=False):
    sweep = abs(end[0]-start[0]) > .05
    floor = _SWEEP_HEIGHT if sweep else _MIN_HEIGHT
    n = max(1, math.ceil(max(abs(a-b) for a,b in zip(start,end))/.5))
    previous = None
    for k in range(n+1):
        q = [a+(b-a)*k/n for a,b in zip(start,end)]
        low, direction, tips = _tool(q)
        where = '移動経路' if k else '開始姿勢'
        if low < floor:
            operation = '台座の旋回' if sweep else '移動'
            raise ValueError(f'{where}で手先が低いため{operation}できません（推定下端 {low:.0f} mm）')
        if k == 0 and straighten and meshes is not None and direction < _MIN_DIRECTION:
            previous = [low, direction, *tips]
        if previous is not None:
            # While below the normal inclination, require the entire hand
            # to rise. Once level, use the ordinary limits and never permit
            # re-entry. The lowest AABB corner may switch as J4 rotates.
            current = [low, direction, *tips]
            if any(v+1e-9 < p for v,p in zip(current, previous)):
                raise ValueError('手首を戻す途中で手先が下がるため準備できません')
            previous = current if direction < _MIN_DIRECTION else None
        if direction < _MIN_DIRECTION and (previous is None or (k == n and not entry)):
            raise ValueError(f'{where}で手先が下を向きすぎています')
    if meshes is not None:
        reason = meshes.check_group(start, end)
        if reason:
            raise ValueError(reason)


def _checked(origin, path, meshes, first=True):
    if (not isinstance(origin, (list, tuple)) or len(origin) != 7 or
            not isinstance(path, dict)):
        raise ValueError('開始姿勢または経路が不正です')
    plan = LocalPlan(list(origin), path)
    start = list(origin[:6])
    entry = plan.kind == 'wrist'
    if entry and (not first or meshes is None):
        raise ValueError('J4の復帰には開始時の干渉確認が必要です')
    straighten = first and plan.kind == 'axis' and plan.axes == [4] and plan.target[4] == 0.
    # The short continuation of manual wrist recovery may still point
    # down. It must keep rising over the entire arc, like the first leg.
    continuation=(first and plan.kind=='axis' and plan.axes==[4] and plan.speed==2
                  and abs(abs(start[4])-WRIST_ENTRY)<=.20001
                  and plan.target[4]==math.copysign(LIMITS[4]-2.,start[4]))
    _segment(start, plan.target, meshes, straighten or entry or continuation, entry or continuation)
    # Align sends independent short commands, not simultaneous interpolation.
    # Include the cases where one axis moves before the others respond.
    if plan.kind == 'align' and len(plan.axes) > 1:
        for i in plan.axes:
            others = [j for j in plan.axes if j != i]
            for bits in product((False, True), repeat=len(others)):
                a = start[:]
                for j, moved in zip(others, bits):
                    if moved:
                        a[j] = plan.target[j]
                b = a[:]
                b[i] = plan.target[i]
                _segment(a, b, meshes)
    return plan


def check_step(origin, path, meshes):
    """Raise ValueError if a measured transition cannot be executed."""
    _checked(origin, path, meshes)


def build_inward(origin,axis,meshes):
    """A fixed one-axis sequence, never a general out-of-range target."""
    q=list(origin)
    targets=inward_targets(q)
    if type(axis) is not int or axis not in targets or meshes is None:
        raise ValueError('復帰対象を確認してください')
    paths=[dict(kind='inward',joint=axis,speed=2)]
    if axis==4:
        paths=[dict(kind='wrist',speed=2),dict(kind='axis',joint=4,goal=targets[4],speed=2)]
    steps=[]
    for path in paths:
        plan=_checked(q,path,meshes)
        steps.append(dict(label=f'J{axis}を内側へ戻す',target=plan.target,
                          path=path,duration=plan.duration))
        q[:6]=plan.target
    return dict(kind='inward',program='inward',speed=2,origin=list(origin),
                steps=steps,target=steps[-1]['target'],
                duration=sum(step['duration']+3. for step in steps))


def _clamp(value, lower, upper):
    return min(upper, max(lower, value))


def build_program(origin, request, meshes=None):
    """Build a complete preview or fail before returning any executable step."""
    if (not isinstance(request, dict) or request.get('kind') != 'program' or
            request.get('program') not in ('sweep', 'reach', 'wrist', 'custom')):
        raise ValueError('動作プログラムを選んでください')
    name, speed = request['program'], request.get('speed')
    if type(speed) is not int or speed not in SYNC_RANGES:
        raise ValueError('速度は2、5、10°/秒です')
    if name != 'custom' and 'delta' in request:
        raise ValueError('移動量はカスタムのみ指定できます')
    if (not isinstance(origin, (list, tuple)) or len(origin) != 7 or
            not all(type(x) in (int, float) and -360 <= x <= 360 for x in origin)):
        raise ValueError('開始角が不正です')
    q = list(origin)
    correction(q)  # reject distant readings before considering a wrist move
    steps = []

    def add(label, path):
        try:
            first = not steps or len(steps)==1 and steps[0]['path']['kind']=='wrist'
            plan = _checked(q, path, meshes, first=first)
        except ValueError as exc:
            raise ValueError(f'{label}　{exc}') from exc
        steps.append(dict(label=label, target=plan.target, path=path, duration=plan.duration))
        q[:6] = plan.target

    def axis(label, i, goal):
        if abs(round(q[i], 1)-goal) >= .19:
            add('準備・'+label, dict(kind='axis', joint=i, goal=goal, speed=speed))

    # Straighten the wrist before changing the arm inclination or forearm
    # roll. No sign assumption on J4; test its entire arc at this J3 angle.
    if abs(q[4]) > LIMITS[4]:
        add('準備・J4を内側に戻して保持', dict(kind='wrist',speed=2))
    axis('手首をまっすぐにする', 4, 0.)
    if correction(q):
        add('準備・関節を端から離す', dict(kind='align', speed=2))
    # Keep a nearby posture, with the forearm horizontal or slightly raised.
    # From a folded posture, reducing J2 first lifts the hand clear of the
    # base. For a raised elbow avoid dipping the hand by lowering J1 first.
    shoulder = _clamp(round(q[1], 1), -55., 0.)
    elbow = _clamp(round(q[2], 1), max(0., -shoulder-20.), min(50., -shoulder))
    moves = [('肘の位置を合わせる', 2, elbow), ('肩の位置を合わせる', 1, shoulder)]
    if shoulder < q[1]:
        moves.reverse()
    for move in moves:
        axis(*move)
    for i, label in ((3, '前腕'), (5, '手首の回転'), (0, '台座')):
        axis(label+'に余裕を取る', i, _clamp(round(q[i], 1), -115., 115.))
    if name == 'custom':
        delta = request.get('delta')
        if not isinstance(delta, list):
            raise ValueError('カスタムの移動量を指定してください')
        add('カスタム', dict(kind='group', speed=speed, delta=delta[:]))
    else:
        label, first, second = {
            'sweep': ('左右スイング', 0, 5),
            'reach': ('リーチ', 1, 2),
            'wrist': ('手首の回転', 3, 5),
        }[name]
        d = min(12, SYNC_RANGES[speed])
        delta = [0.]*6
        delta[first], delta[second] = d, -d
        add(label, dict(kind='group', speed=speed, delta=delta))
        add(label+'・準備姿勢に戻す', dict(kind='group', speed=speed, delta=[-x for x in delta]))
    return steps
