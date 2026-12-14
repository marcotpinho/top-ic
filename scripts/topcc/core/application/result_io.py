"""Read result artifacts in plain or gzip format without changing content hashes."""

import gzip
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def result_path(path):
    path = Path(path)
    if path.suffix != ".gz" and not path.is_file():
        compressed = path.with_suffix(path.suffix + ".gz")
        if compressed.is_file():
            return compressed
    return path


def open_result(path):
    path = result_path(path)
    return gzip.open(path, "rb") if path.suffix == ".gz" else path.open("rb")


def read_result_bytes(path):
    with open_result(path) as stream:
        return stream.read()


def read_result(path):
    with open_result(path) as stream:
        return json.load(stream)


def result_digest(path):
    with open_result(path) as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compress_result(path):
    """Verify the gzip copy against the original before removing the plain file."""
    source = Path(path)
    if source.suffix == ".gz":
        return source
    target = source.with_suffix(source.suffix + ".gz")
    if not source.is_file() and target.is_file():
        return target
    before = source.stat()
    if target.exists():
        if result_digest(source) != result_digest(target):
            raise ValueError(f"Existing compressed result differs: {source}")
    else:
        digest = hashlib.sha256()
        with NamedTemporaryFile(dir=source.parent, suffix=".json.gz", delete=False) as temp:
            temporary = Path(temp.name)
        try:
            with source.open("rb") as original, temporary.open("wb") as output:
                with gzip.GzipFile(filename="", fileobj=output, mode="wb", mtime=0, compresslevel=6) as encoded:
                    for block in iter(lambda: original.read(1024 * 1024), b""):
                        digest.update(block)
                        encoded.write(block)
                output.flush()
                os.fsync(output.fileno())
            if result_digest(temporary) != digest.hexdigest():
                raise ValueError(f"Gzip verification failed: {source}")
            current = source.stat()
            if (current.st_size, current.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                raise ValueError(f"Result changed during compression: {source}")
            os.chmod(temporary, before.st_mode & 0o777)
            os.utime(temporary, ns=(before.st_atime_ns, before.st_mtime_ns))
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    source.unlink()
    return target
