"""Read selected sections from large archived result files."""

import gzip
import io
import json


def read_raw(directory, sections=()):
    path = directory / 'result.json'
    if not path.exists():
        path = directory / 'result.json.gz'
    with (gzip.open if path.suffix == '.gz' else open)(path, 'rb') as stream:
        if not sections:
            return json.load(stream)
        result = {}
        for line in stream:
            for name, indent, closing in sections:
                prefix = b' ' * indent + json.dumps(name).encode() + b': '
                if not line.startswith(prefix):
                    continue
                buf = io.BytesIO()
                buf.write(line[len(prefix):])
                end = b' ' * indent + closing
                for part in stream:
                    buf.write(part)
                    if part.rstrip().rstrip(b',') == end:
                        break
                result[name] = json.loads(buf.getvalue().rstrip().rstrip(b','))
                break
            if len(result) == len(sections):
                return result
        raise ValueError((path, result.keys()))
