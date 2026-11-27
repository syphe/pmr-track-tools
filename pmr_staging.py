"""Staging directories for artifacts published by a same-volume rename."""

from contextlib import contextmanager
from pathlib import Path
import shutil
from uuid import uuid4


@contextmanager
def staging_directory(parent, prefix):
    parent = Path(parent).resolve(strict=True)
    work = parent / f"{prefix}{uuid4().hex[:12]}"
    # On Windows tempfile creates a private directory. Its ACL can survive a rename.
    work.mkdir()
    try:
        yield work
    finally:
        if work.resolve() != work:
            raise OSError(f"Staging directory path changed: {work}")
        shutil.rmtree(work)
