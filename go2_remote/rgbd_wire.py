"""Versioned lossless RGB-D packets. No pickle, objects, or unbounded inflate."""
import json
import struct
import zlib

MAX_RAW = 8 * 1024 * 1024
MAX_HEADER = 16384
MAGIC = b'G2D1'
DTYPES = {'|u1': 1, '<u2': 2, '<f4': 4}


def pack(metadata, arrays):
    import numpy as np
    specs, parts = {}, []
    for name, array in arrays.items():
        array = np.ascontiguousarray(array)
        dtype = array.dtype.str
        if dtype not in DTYPES:
            raise ValueError('Unsupported wire dtype')
        specs[name] = {'shape': list(array.shape), 'dtype': dtype}
        parts.append(array.tobytes())
    raw = b''.join(parts)
    header = json.dumps({'version': 1, 'metadata': metadata, 'arrays': specs},
                        allow_nan=False, separators=(',', ':')).encode()
    if len(raw) > MAX_RAW or len(header) > MAX_HEADER:
        raise ValueError('Packet exceeds limit')
    return MAGIC + struct.pack('!I', len(header)) + header + zlib.compress(raw, 1)


def unpack(packet):
    import numpy as np
    if len(packet) < 8 or len(packet) > MAX_RAW + MAX_HEADER + 65536 or packet[:4] != MAGIC:
        raise ValueError('Invalid packet')
    size = struct.unpack('!I', packet[4:8])[0]
    if not 0 < size <= MAX_HEADER or 8 + size >= len(packet):
        raise ValueError('Invalid header length')
    header = json.loads(packet[8:8 + size])
    if not isinstance(header, dict) or header.get('version') != 1:
        raise ValueError('Unsupported packet version')
    specs, metadata = header.get('arrays'), header.get('metadata')
    if not isinstance(specs, dict) or len(specs) > 4 or not isinstance(metadata, dict):
        raise ValueError('Invalid metadata')
    total, layouts = 0, []
    for name, spec in specs.items():
        if not isinstance(spec, dict) or spec.get('dtype') not in DTYPES:
            raise ValueError('Invalid array type')
        shape = spec.get('shape')
        if not isinstance(shape, list) or not 1 <= len(shape) <= 3:
            raise ValueError('Invalid shape')
        count = 1
        for value in shape:
            if type(value) is not int or not 1 <= value <= 4096:
                raise ValueError('Invalid dimension')
            count *= value
        length = count * DTYPES[spec['dtype']]
        total += length
        if total > MAX_RAW:
            raise ValueError('Inflate budget exceeded')
        layouts.append((name, shape, spec['dtype'], length))
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(packet[8 + size:], total + 1)
    except zlib.error as exc:
        raise ValueError('Invalid compressed body') from exc
    if len(raw) != total or not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
        raise ValueError('Invalid compressed size or trailing data')
    arrays, offset = {}, 0
    for name, shape, dtype, length in layouts:
        arrays[name] = np.frombuffer(raw, dtype=dtype, count=length // DTYPES[dtype], offset=offset).reshape(shape)
        offset += length
    return metadata, arrays
