"""Generate a reviewed copy of the observed Go2 script; never overwrite it.

No execution, camera access, service stop, or deployment occurs here.
"""
import argparse
import hashlib
from pathlib import Path

SOURCE_SHA256 = 'c1e07b660d055e4077e6cb2073ed937ed665fc0295cbb2f6020107d9a9c4d55c'


def prepare(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        raise ValueError('Reference source has changed: inspect it before updating the patch')
    source = raw.decode('utf-8')
    def replace(old, new):
        nonlocal source
        if source.count(old) != 1:
            raise ValueError('Patch anchor is not unique')
        source = source.replace(old, new)
    replace('import cv2\n', 'from go2_remote.rgbd_export import RgbdExporter\n\nimport cv2\n')
    replace("        self.ok = False\n", "        self.ok = False\n        self.received = 0.0\n")
    replace('                    self.pose = p\n', '                    self.pose = p\n                    self.received = time.monotonic()\n')
    replace('    align = rs.align(rs.stream.color)',
            '    exporter.color_to_depth = profile.get_stream(rs.stream.color).get_extrinsics_to(profile.get_stream(rs.stream.depth))\n'
            '    exporter.serial = profile.get_device().get_info(rs.camera_info.serial_number)\n'
            '    align = rs.align(rs.stream.color)')
    replace('        frames = align.process(frames)', '        received_unix = time.time()\n        frames = align.process(frames)')
    replace('        color = np.asanyarray(c.get_data())\n',
            '        with odom.lock:\n'
            '            export_pose, export_received = odom.pose, odom.received\n'
            '        exporter.capture(c, d, intr, scale, export_pose, export_received, received_unix)\n'
            '        color = np.asanyarray(c.get_data())\n')
    replace('        if cloud.set_mode(\'world\' if pose is not None else \'body\'):',
            '        if not offload and cloud.set_mode(\'world\' if pose is not None else \'body\'):')
    replace('        if now - last_det_t >= 1.0 / DETECT_HZ:',
            '        if not offload and now - last_det_t >= 1.0 / DETECT_HZ:')
    replace('        if now - last_acc_t >= 1.0 / ACC_HZ:',
            '        if not offload and now - last_acc_t >= 1.0 / ACC_HZ:')
    replace('    odom.start()\n',
            "    offload = os.environ.get('GO2_REMOTE_OFFLOAD', '0') == '1'\n"
            '    exporter = RgbdExporter(dict(yaw=CAM_YAW, pitch=CAM_PITCH, x=CAM_X, y=CAM_Y, z=CAM_Z))\n'
            '    odom.start()\n')
    replace('    from ultralytics import YOLO\n    model = YOLO(WEIGHTS)\n',
            '    model = None\n    if not offload:\n        from ultralytics import YOLO\n        model = YOLO(WEIGHTS)\n')
    replace("    print('[init] loading YOLOv8 tomato weights: %s' % WEIGHTS, flush=True)\n",
            "    if not offload:\n        print('[init] loading YOLOv8 tomato weights: %s' % WEIGHTS, flush=True)\n")
    replace("    print('[init] model loaded', flush=True)\n",
            "    print('[init] RGB-D offload: Go2 detector disabled; PC performs inference' if offload else '[init] model loaded', flush=True)\n")
    replace("    print('[ready] http://0.0.0.0:%d/all  (4画面合成) /map /3d /stream' % PORT, flush=True)\n",
            "    if offload:\n        print('[ready] RGB-D export on loopback:8093; legacy map/3d/all disabled', flush=True)\n"
            "    else:\n        print('[ready] http://0.0.0.0:%d/all  (4画面合成) /map /3d /stream' % PORT, flush=True)\n")
    replace('    threading.Thread(target=render_loop, daemon=True).start()\n',
            '    if not offload:\n        threading.Thread(target=render_loop, daemon=True).start()\n')
    # In offload mode old map/3d are unavailable; do not synthesize a live map.
    replace('    threading.Thread(target=compose_loop, daemon=True).start()\n',
            '    if not offload:\n        threading.Thread(target=compose_loop, daemon=True).start()\n')
    compile(source, '<prepared-go2-source>', 'exec')
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('output')
    args = parser.parse_args()
    source = prepare(Path(args.source).read_bytes())
    with Path(args.output).open('x', encoding='utf-8', newline='\n') as target:
        target.write(source)
    print('Prepared copy only:', args.output)


if __name__ == '__main__':
    main()
