"""Atomic replacement for small, local, recreatable cache files."""

import os
import tempfile
from pathlib import Path


def write_atomic(path: Path, data: bytes):
    path.parent.mkdir(exist_ok=True, parents=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            name = f.name
            f.write(data)
        os.replace(name, path)
    finally:
        if name:
            Path(name).unlink(missing_ok=True)
