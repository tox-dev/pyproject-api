from __future__ import annotations

__lazy_modules__ = ["shutil"]

import os
import stat
import sys
from shutil import rmtree
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def ensure_empty_dir(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
        path.mkdir()
    elif _is_junction(path):
        path.rmdir()
        path.mkdir()
    elif path.exists():
        if path.is_dir():
            for sub_path in path.iterdir():
                if _is_junction(sub_path):
                    sub_path.rmdir()
                elif sub_path.is_dir() and not sub_path.is_symlink():
                    rmtree(sub_path)
                else:
                    sub_path.unlink()
        else:
            path.unlink()
            path.mkdir()
    else:
        path.mkdir(parents=True)


def _is_junction(path: Path) -> bool:
    if sys.platform != "win32":
        return False
    if sys.version_info >= (3, 12):
        return path.is_junction()
    try:  # pragma: no cover # Windows Python 3.11 fallback
        return os.lstat(path).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except OSError:  # pragma: no cover # Windows Python 3.11 fallback
        return False


__all__ = [
    "ensure_empty_dir",
]
