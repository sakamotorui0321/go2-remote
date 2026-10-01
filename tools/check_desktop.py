"""Bounded, read-only live smoke check; writes JSON metadata, never sensor files.

Usage: python tools/check_desktop.py --url http://127.0.0.1:8091
Reads one image per source/quality and up to five L2 clouds. No control requests.
"""
import argparse
import hashlib
import io
import json
import time
import urllib.request
from datetime import datetime, timezone

from PIL import Image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True)
    args = parser.parse_args()
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    result = {'started_utc': datetime.now(timezone.utc).isoformat(), 'url': args.url,
              'frames': [], 'cloud_attempts': [], 'passed': False}
    try:
        def read(path):
            with client.open(args.url.rstrip('/') + path, timeout=6) as response:
                body = response.read(8 * 1024 * 1024 + 1)
                if len(body) > 8 * 1024 * 1024:
                    raise ValueError('oversized response')
                return body
        result['status'] = json.loads(read('/api/status'))
        result['config'] = json.loads(read('/api/config'))
        assert result['status']['deployment'] == 'desktop'
        assert result['status']['control_enabled'] is False
        assert result['status']['upstream']['reachable'] is True
        for source in ('front', 'rgb', 'depth'):
            for quality, width in (('low', 480), ('balanced', 800), ('original', None)):
                body = read('/api/frame?source=%s&quality=%s' % (source, quality))
                with Image.open(io.BytesIO(body)) as image:
                    image.load()
                    size = list(image.size)
                    assert image.format == 'JPEG'
                    if width is not None:
                        assert image.width <= width
                result['frames'].append({'source': source, 'quality': quality, 'size': size,
                                         'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()})
        for _ in range(5):
            cloud = json.loads(read('/api/cloud?source=external-lidar&limit=1000'))
            count = len(cloud.pop('points'))
            result['cloud_attempts'].append(dict(cloud, returned_points=count))
            if cloud['state'] == 'fresh' and count > 0:
                assert count <= 1000
                assert 0 <= cloud['age_seconds'] < 2
                result['passed'] = True
                break
            time.sleep(0.5)
        assert result['passed'], 'L2 cloud not received'
    except Exception as exc:
        result['error'] = '%s: %s' % (type(exc).__name__, exc)
        result['passed'] = False
    result['ended_utc'] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
